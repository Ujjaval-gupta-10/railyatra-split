"""Latency benchmark for RailYatra Split across major Indian Railways corridors."""

from __future__ import annotations

import statistics
import sys
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db import SessionLocal  # noqa: E402
from app.services.router import find_routes  # noqa: E402

CORRIDORS = [
    ("NDLS", "PNBE"),
    ("NDLS", "CNB"),
    ("NDLS", "HWH"),
    ("NDLS", "BCT"),
    ("BCT", "ADI"),
    ("MAS", "SBC"),
    ("HWH", "MAS"),
    ("PNBE", "LTT"),
    ("YPR", "NZM"),
    ("PUNE", "NDLS"),
]


def main() -> None:
    times_ms: list[float] = []
    with SessionLocal() as db:
        for src, dst in CORRIDORS:
            t0 = time.perf_counter()
            try:
                res = find_routes(db, src, dst, min_buffer=45, max_buffer=240)
                dt = (time.perf_counter() - t0) * 1000.0
                times_ms.append(dt)
                print(
                    f"{src:>4} -> {dst:<4} | {dt:6.1f} ms | "
                    f"direct={len(res.direct):>2} splits={len(res.splits):>2}"
                )
            except ValueError as exc:
                print(f"{src:>4} -> {dst:<4} | SKIP ({exc})")

    if times_ms:
        s = sorted(times_ms)
        p50 = statistics.median(s)
        p95 = s[min(len(s) - 1, int(len(s) * 0.95))]
        print(f"\nSummary: n={len(s)} | p50={p50:.1f} ms | p95={p95:.1f} ms | max={max(s):.1f} ms")


if __name__ == "__main__":
    main()
