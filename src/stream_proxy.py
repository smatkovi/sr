#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Loopback proxy for Sveriges Radio live streams.

Harmattan's gstreamer cannot do TLS, so wget from /opt/wunderw (modern
OpenSSL) fetches the stream and this proxy re-serves it to gstreamer as plain
HTTP on 127.0.0.1.

Since 1.4.3 the fetching runs on its own, independent of the player:

* wget's bytes go into a buffer; the player reads from it. When the network
  stalls (train, mobile data) wget is restarted after a few seconds without
  data, while gstreamer keeps playing what it already has.
* SR's servers start every connection with a burst of the last seconds of
  audio. After a reconnect that burst overlaps with what was already played;
  the repeated part is estimated (burst length minus the gap) and cut at an
  MP3 frame boundary, so at most a fraction of a second repeats.
* Before the first byte goes to the player a few seconds are collected, so
  gstreamer starts with a reserve instead of running dry at the first gap.

Runs on Python 2.6 (the device) and Python 3 (tests on the PC).
"""

import os
import select
import socket
import subprocess
import sys
import threading
import time

# Without a browser-like user agent SR's Akamai answers every request with
# 403 -- the stream as well. See the comment in sr.
USER_AGENT = ("Mozilla/5.0 (MeeGo; NokiaN9) AppleWebKit/534.13 "
              "(KHTML, like Gecko) NokiaBrowser/8.5.0 Mobile Safari/534.13")
WGET = os.environ.get("SR_WGET", "/opt/wunderw/bin/wget")

PREFILL = int(os.environ.get("SR_PREFILL", 96000))    # bytes, ~8 s at 96 kbit/s
PREFILL_WAIT = 10.0         # longest wait for the prefill before playing anyway
STALL = float(os.environ.get("SR_STALL", 6))          # s without data -> reconnect
MAX_BUFFER = 2 * 1024 * 1024
OVERLAP_TAIL = 2048         # bytes of old stream searched for in the new one
BURST_TIME = 1.0            # s: the server's burst arrives within this
DEFAULT_RATE = 19000        # bytes/s; "p2-mp3-96" really runs at ~150 kbit/s


def log(msg):
    sys.stderr.write("[PROXY] %s\n" % msg)
    sys.stderr.flush()


def to_bytes(s):
    if isinstance(s, bytes):
        return s
    return s.encode("ascii")


class StreamBuffer(object):
    """Bytes in arrival order, addressed by absolute stream offset."""

    def __init__(self, limit=MAX_BUFFER):
        self.cond = threading.Condition()
        self.chunks = []
        self.start = 0          # offset of chunks[0]
        self.end = 0            # offset after the last byte
        self.limit = limit
        self.closed = False

    def put(self, data):
        self.cond.acquire()
        try:
            self.chunks.append(data)
            self.end += len(data)
            while self.end - self.start > self.limit and len(self.chunks) > 1:
                self.start += len(self.chunks.pop(0))
            self.cond.notify_all()
        finally:
            self.cond.release()

    def close(self):
        self.cond.acquire()
        try:
            self.closed = True
            self.cond.notify_all()
        finally:
            self.cond.release()

    def wait_for(self, nbytes, timeout):
        """Wait until nbytes are buffered (or timeout); return the start offset."""
        deadline = time.time() + timeout
        self.cond.acquire()
        try:
            while self.end - self.start < nbytes and not self.closed:
                left = deadline - time.time()
                if left <= 0:
                    break
                self.cond.wait(left)
            return self.start
        finally:
            self.cond.release()

    def read_from(self, pos, timeout=1.0):
        """Bytes from offset pos on; waits up to timeout for new ones.
        Returns (data, new_pos); data is empty on timeout."""
        self.cond.acquire()
        try:
            if self.end <= pos and not self.closed:
                self.cond.wait(timeout)
            if pos < self.start:
                log("player fell behind, skipping %d bytes" % (self.start - pos))
                pos = self.start
            if self.end <= pos:
                return b"", pos
            out = []
            off = self.start
            for c in self.chunks:
                nxt = off + len(c)
                if nxt > pos:
                    out.append(c[max(0, pos - off):])
                off = nxt
            data = b"".join(out)
            return data, pos + len(data)
        finally:
            self.cond.release()


def cut_overlap(tail, new):
    """Index in new after which the stream continues past tail, or -1."""
    if not tail:
        return 0
    i = new.find(tail)
    if i < 0:
        return -1
    return i + len(tail)


def find_frame(data, start):
    """Offset of the next MP3 frame header at or after start, or -1."""
    i = data.find(b"\xff", start)
    while 0 <= i < len(data) - 1:
        b = data[i + 1:i + 2]
        if b and (ord(b) & 0xE0) == 0xE0:
            return i
        i = data.find(b"\xff", i + 1)
    return -1


class Fetcher(threading.Thread):
    """Keeps one wget running and feeds the buffer; reconnects on its own."""

    def __init__(self, url, buf):
        threading.Thread.__init__(self)
        self.daemon = True
        self.url = url
        self.buf = buf
        self.running = True
        self.proc = None
        self.lock = threading.Lock()
        self.tail = b""
        self.connects = 0
        self.rate = float(DEFAULT_RATE)
        self.rate_known = False

    def stop(self):
        self.running = False
        self._kill()

    def _kill(self):
        self.lock.acquire()
        try:
            p, self.proc = self.proc, None
        finally:
            self.lock.release()
        if p is None:
            return
        try:
            p.terminate()
        except Exception:
            pass
        try:
            p.wait()
        except Exception:
            pass

    def _spawn(self):
        devnull = open(os.devnull, "wb")
        try:
            self.proc = subprocess.Popen(
                [WGET, "--user-agent=" + USER_AGENT, "-q", "-O", "-",
                 "--timeout=20", "--tries=1", self.url],
                stdout=subprocess.PIPE, stderr=devnull,
                # close_fds: otherwise wget inherits the listening socket and
                # keeps the port after the proxy is gone.
                close_fds=True)
        finally:
            devnull.close()
        return self.proc.stdout.fileno(), self.proc.pid

    def _trim_burst(self, pending, began, now, last_old):
        """Cut the start of a new connection that repeats audio already
        passed on. SR's server starts each connection with a burst of the
        last seconds; the bytes differ between connections (re-encoded), so
        the repeat is estimated from time: burst length minus the gap."""
        cut = cut_overlap(self.tail, pending)
        if cut >= 0:
            log("overlap found by bytes, %d bytes cut" % cut)
            return pending[cut:]
        burst = len(pending) - self.rate * (now - began)
        gap = began - last_old
        skip = int(burst - gap * self.rate)
        if skip <= 0:
            log("no repeat to cut (burst %d bytes, gap %.1f s)" % (burst, gap))
            return pending
        skip = min(skip, len(pending))
        sync = find_frame(pending, skip)
        if sync >= 0:
            skip = sync
        log("cut %d repeated bytes (~%.1f s; burst %d bytes, gap %.1f s)"
            % (skip, skip / self.rate, burst, gap))
        return pending[skip:]

    def run(self):
        backoff = 1.0
        last_old = None         # time of the last byte of the previous connection
        while self.running:
            self.connects += 1
            try:
                fd, pid = self._spawn()
            except Exception as e:
                log("wget did not start: %s" % e)
                time.sleep(backoff)
                backoff = min(backoff * 2, 8.0)
                continue
            log("connection %d, wget pid %d" % (self.connects, pid))
            got = 0
            began = time.time()
            last = began
            mark = None         # (time, bytes) once the burst is over
            # after a reconnect: hold the first second back to trim the repeat
            pending = None
            if last_old is not None:
                pending = b""
            while self.running:
                r = select.select([fd], [], [], 0.25)[0]
                now = time.time()
                data = b""
                if r:
                    data = os.read(fd, 16384)
                    if not data:
                        log("wget ended after %d bytes" % got)
                        break
                    got += len(data)
                    last = now
                elif now - last > STALL:
                    log("no data for %.0f s, reconnecting" % (now - last))
                    break
                # steady byte rate, measured after the burst
                if mark is None and now - began > BURST_TIME + 1:
                    mark = (now, got)
                elif mark is not None and now - mark[0] > 5:
                    measured = (got - mark[1]) / (now - mark[0])
                    if self.rate_known:
                        self.rate = 0.7 * self.rate + 0.3 * measured
                    else:
                        self.rate, self.rate_known = measured, True
                    mark = (now, got)
                if pending is not None:
                    pending += data
                    if now - began < BURST_TIME:
                        continue
                    data = self._trim_burst(pending, began, now, last_old)
                    pending = None
                if data:
                    self.buf.put(data)
                    self.tail = (self.tail + data)[-OVERLAP_TAIL:]
            if pending:
                self.buf.put(pending)
            if got:
                last_old = last
            self._kill()
            if not self.running:
                break
            if got > 64 * 1024:
                backoff = 1.0       # that connection worked
            log("reconnect in %.0f s" % backoff)
            time.sleep(backoff)
            backoff = min(backoff * 2, 8.0)
        self.buf.close()


def serve_client(client, buf):
    try:
        request = client.recv(4096)
        log("client request: %s" % request.split(b"\r\n")[0])
        client.sendall(b"HTTP/1.1 200 OK\r\n"
                       b"Content-Type: audio/mpeg\r\n"
                       b"Transfer-Encoding: chunked\r\n"
                       b"Connection: keep-alive\r\n"
                       b"Cache-Control: no-cache\r\n\r\n")
        pos = buf.wait_for(PREFILL, PREFILL_WAIT)
        # a player that reconnects later should not hear old audio
        pos = max(pos, buf.end - 2 * PREFILL)
        sent = 0
        while True:
            data, pos = buf.read_from(pos, 1.0)
            if not data:
                if buf.closed:
                    break
                continue
            client.sendall(to_bytes("%x\r\n" % len(data)) + data + b"\r\n")
            sent += len(data)
        client.sendall(b"0\r\n\r\n")
    except Exception as e:
        log("client gone: %s" % e)
    try:
        client.close()
    except Exception:
        pass


def stream_proxy(url, port):
    log("stream proxy on port %d for %s" % (port, url))
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", port))
    except Exception as e:
        log("bind error: %s" % e)
        return
    sock.listen(5)

    buf = StreamBuffer()
    fetcher = Fetcher(url, buf)
    fetcher.start()             # collect the prefill while the player starts

    sys.stdout.write("READY:%d\n" % port)
    sys.stdout.flush()

    sock.settimeout(1.0)
    clients = []
    try:
        while True:
            try:
                client, addr = sock.accept()
            except socket.timeout:
                continue
            log("new client from %s" % str(addr))
            t = threading.Thread(target=serve_client, args=(client, buf))
            t.daemon = True
            t.start()
            clients = [c for c in clients if c.is_alive()] + [t]
    except KeyboardInterrupt:
        pass
    except Exception as e:
        log("accept error: %s" % e)
    finally:
        # stop and join everything before the interpreter shuts down, or
        # Python 2.6 tears the module down under the running threads
        fetcher.stop()
        buf.close()
        fetcher.join(3)
        for t in clients:
            t.join(2)
        sock.close()


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.stdout.write("Usage: stream_proxy.py <url> <port>\n")
        sys.exit(1)
    import signal
    # the app stops us with SIGTERM; make sure wget goes with us
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    stream_proxy(sys.argv[1], int(sys.argv[2]))
