#!/usr/bin/env python3
"""stream_proxy.py against a fake wget: the stream stalls once, the proxy
reconnects and trims the repeated burst by time. The player must see the
counters in order with exactly one seam, which may repeat or skip at most
half a second."""
import os, socket, struct, subprocess, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp()
env = dict(os.environ, SR_WGET=os.path.join(HERE, "fake_wget.py"), SR_STALL="2",
           FAKE_T0=str(time.time() - 30), FAKE_MARKER=os.path.join(tmp, "m"), FAKE_STALL_AFTER="9")
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
log = open(os.path.join(tmp, "proxy.log"), "w")
p = subprocess.Popen([sys.executable, os.path.join(HERE, "..", "src", "stream_proxy.py"), "fake", str(port)],
                     env=env, stdout=subprocess.PIPE, stderr=log)
ok = []
try:
    assert p.stdout.readline().startswith(b"READY:")
    c = socket.create_connection(("127.0.0.1", port)); c.sendall(b"GET /stream HTTP/1.1\r\n\r\n")
    raw = b""; t_first = None; deadline = time.time() + 20
    c.settimeout(0.5)
    while time.time() < deadline:
        try:
            d = c.recv(65536)
        except socket.timeout:
            continue
        if not d: break
        if t_first is None and b"\r\n\r\n" in raw + d: t_first = time.time()
        raw += d
    c.close()
    body = raw.split(b"\r\n\r\n", 1)[1]
    data = b""
    while body:                                   # de-chunk
        line, _, rest = body.partition(b"\r\n")
        n = int(line, 16)
        if n == 0 or len(rest) < n + 2: data += rest[:n]; break
        data += rest[:n]; body = rest[n + 2:]
    words = []
    for k in range(0, len(data) - 5, 6):
        f = data[k:k + 6]
        assert f[:2] == b"\xff\xfb", "frame boundary lost at %d" % k
        n = 0
        for b in f[2:]:
            n = n * 254 + b
        words.append(n % 10**9)
    steps = [b - a for a, b in zip(words, words[1:])]
    bad = [(i, s) for i, s in enumerate(steps) if s != 1]
    print("counters", len(words), "from", words[0], "to", words[-1], "irregular steps", bad[:5])
    ok.append(len(words) > 12000 * 17 // 6)           # burst + ~17 s live, despite the stall
    ok.append(len(bad) <= 1 and all(abs(s - 1) <= 12000 // 6 // 2 for i, s in bad))
finally:
    p.terminate(); p.wait(); log.close()
    print(open(os.path.join(tmp, "proxy.log")).read())
print("all ok" if all(ok) and len(ok) == 2 else "FAILED")
sys.exit(0 if all(ok) and len(ok) == 2 else 1)
