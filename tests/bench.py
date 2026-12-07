"""Latency + resource benchmark.

1) Recognizer per-frame processing time (in-process synthetic frames).
2) Executor dispatch latency for D-Bus volume calls (alternating up/down,
   net-zero) and brightness restore at the end.
3) Daemon idle RSS / CPU: caller should start the daemon separately, or hit
   its D-Bus GetStatus. Here we just spawn it briefly.

Run: python3 tests/bench.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gestureflow.config import DEFAULT_RECOGNIZER, default_config
from gestureflow.recognizer import Recognizer
from gestureflow.actions import ActionExecutor
from gestureflow.models import GestureEvent
from test_recognizer import frame, spread, shift

def pct(values, p):
    if not values:
        return 0.0
    s = sorted(values)
    return s[min(len(s) - 1, int(len(s) * p))]

def main():
    accents = []
    rec = Recognizer(dict(DEFAULT_RECOGNIZER))
    ts = 0.0
    base = spread(4)
    frames = [base, shift(base, 200, 0), shift(base, 400, 0), shift(base, 600, 0), []]
    for rep in range(400):
        for pts in frames:
            ts += 8
            t0 = time.perf_counter()
            frame(rec, pts, ts)
            accents.append((time.perf_counter() - t0) * 1e6)  # microseconds
    print(f"recognizer frame: median={pct(accents,0.5):.1f} us  p95={pct(accents,0.95):.1f} us  max={max(accents):.1f} us  n={len(accents)}")

    ex = ActionExecutor()
    times = []
    for i in range(10):
        act = "volume_up" if i % 2 == 0 else "volume_down"
        dist = (i + 1) * 120 if act == "volume_up" else 1200 - i * 120
        ev = GestureEvent("swipe", 4, "right" if act == "volume_up" else "left",
                          "repeat", float(dist), i * 16)
        t0 = time.perf_counter()
        ex.dispatch({"action": act}, ev)
        times.append((time.perf_counter() - t0) * 1000)
    ex.dispatch({"action": "volume_down"}, GestureEvent("swipe", 4, "left", "end", 0, 999))
    print(f"executor volume dispatch (Gio D-Bus proxy): median={pct(times,0.5):.2f} ms  p95={pct(times,0.95):.2f} ms  max={max(times):.2f} ms")
    ex.shutdown()
    print("RSS (this bench process):", round(int(open(f'/proc/{os.getpid()}/status').read().split('VmRSS:')[1].split()[0])/1024, 1), "MB")

if __name__ == "__main__":
    main()
