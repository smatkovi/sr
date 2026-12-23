#!/usr/bin/env python3
"""Stands in for wget in test_proxy.py: a live stream of 4-byte counters.

Every connection starts with a burst of the last BURST seconds (like SR's
servers), then runs in real time. The first connection stalls after
STALL_AFTER seconds (sleeps without sending) -- the proxy has to notice and
reconnect. Later connections add 10**9 to every counter, so their bytes
differ from the first one (SR re-encodes per connection) and the proxy has to
trim the repeated burst by time, not by matching bytes."""
import os, struct, sys, time
T0 = float(os.environ["FAKE_T0"]); RATE = 12000; FRAME = 6; BURST = 10
marker = os.environ["FAKE_MARKER"]; stall_after = float(os.environ.get("FAKE_STALL_AFTER", "0"))
first = not os.path.exists(marker)
open(marker, "a").close()
out = sys.stdout.buffer
shift = 0 if first else 10**9
def word(i):
    """One 6-byte "frame": MP3 sync word, then the counter in base 254 so
    that no byte is 0xff and nothing inside looks like a frame start."""
    n = i + shift; d = []
    for _ in range(4):
        d.append(n % 254); n //= 254
    return b"\xff\xfb" + bytes(reversed(d))
live = int((time.time() - T0) * RATE) // FRAME
pos = max(0, live - BURST * RATE // FRAME)
began = time.time()
while True:
    live = int((time.time() - T0) * RATE) // FRAME
    if live > pos:
        out.write(b"".join(word(i) for i in range(pos, live))); out.flush(); pos = live
    if first and stall_after and time.time() - began > stall_after:
        time.sleep(3600)
    time.sleep(0.05)
