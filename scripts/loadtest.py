"""Load test the status server on synthetic history, on 127.0.0.1 only.

python scripts/loadtest.py --servers 18 --days 14 --requests 40 --concurrency 4
"""

from __future__ import annotations

import argparse
import tempfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from zlwd_monitor.config import Config, Target
from zlwd_monitor.probe import ProbeResult
from zlwd_monitor.server import serve
from zlwd_monitor.store import Store


def fill(store: Store, targets: list[Target], days: float, interval: float) -> int:
    now = time.time()
    rows = [
        (now - i * interval, t.name, "test", 1, 1, 100.0 + i % 50, 3_000_000, 0, "main", "ok")
        for t in targets
        for i in range(int(days * 86400 / interval))
    ]
    store.record(ProbeResult(targets[0].name, "test", now, True), True, 0, "ok")  # creates one full row
    with store._connect() as db:  # bulk insert: record() commits once per row
        db.executemany(
            "INSERT INTO probes (ts, target, region, ok, reachable, latency_ms, block_height, lag, chain, reason) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            rows,
        )
    return len(rows)


def timed(url: str) -> float:
    start = time.perf_counter()
    with urllib.request.urlopen(url, timeout=120) as response:
        response.read()
    return time.perf_counter() - start


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--servers", type=int, default=18)
    ap.add_argument("--days", type=float, default=14)
    ap.add_argument("--interval", type=float, default=60)
    ap.add_argument("--requests", type=int, default=40)
    ap.add_argument("--concurrency", type=int, default=4)
    args = ap.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        targets = [Target(f"s{i}", f"s{i}:443") for i in range(args.servers)]
        config = Config(targets=targets, db_path=str(Path(tmp) / "load.sqlite3"), listen_port=0)
        store = Store(config.db_path)
        print(f"rows: {fill(store, targets, args.days, args.interval)}")
        httpd = serve(config, store)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        for path in ("/healthz", "/api/history?name=s0&hours=24", "/api/status", "/metrics"):
            with ThreadPoolExecutor(args.concurrency) as pool:
                start = time.perf_counter()
                seconds = sorted(pool.map(timed, [base + path] * args.requests))
                total = time.perf_counter() - start
            p50, p95 = seconds[len(seconds) // 2], seconds[int(len(seconds) * 0.95) - 1]
            print(f"{path:<32} p50 {p50 * 1000:8.0f} ms  p95 {p95 * 1000:8.0f} ms  {args.requests / total:8.1f} req/s")
        httpd.shutdown()


if __name__ == "__main__":
    main()
