"""Entry point: python -m zlwd_monitor --config config.toml [--once]"""

from __future__ import annotations

import argparse
import json
import sqlite3
import threading
import time

from .alerts import dispatch, send_test
from .config import load_config
from .drill import run_drill
from .report import build_report
from .runner import reason_code, run_round
from .server import build_status, serve
from .store import Store


def main() -> None:
    ap = argparse.ArgumentParser(description="Zcash lightwalletd endpoint monitor")
    ap.add_argument("--config", required=True)
    ap.add_argument("--once", action="store_true", help="run one round, print JSON, exit")
    ap.add_argument("--backup", metavar="FILE", help="copy the database to FILE, check it, exit")
    ap.add_argument("--test-alert", metavar="NAME", help="send a test message to one alert, exit")
    ap.add_argument(
        "--restore-drill", metavar="FILE", help="back up to FILE, restore it, verify, print the record, exit"
    )
    ap.add_argument("--report", action="store_true", help="print coverage and outage figures as JSON, exit")
    args = ap.parse_args()

    try:
        config = load_config(args.config)
    except ValueError as exc:
        ap.error(str(exc))

    if args.test_alert:
        try:
            send_test(config, args.test_alert)
        except ValueError as exc:
            ap.error(str(exc))
        except Exception as exc:  # never print the URL: webhook URLs are secrets
            raise SystemExit(f"test alert failed: {type(exc).__name__}") from None
        print(f"test alert sent to {args.test_alert}")
        return

    store = Store(config.db_path)

    if args.backup:
        print(f"{store.backup(args.backup)} probes copied to {args.backup}")
        return

    if args.report:
        print(json.dumps(build_report(config, store), indent=2))
        return

    if args.restore_drill:
        try:
            record = run_drill(config, store, args.restore_drill)
        except (RuntimeError, OSError, sqlite3.Error) as exc:
            raise SystemExit(f"restore drill failed: {exc}") from None
        print(json.dumps(record, indent=2))
        return

    if args.once:
        out = [
            {
                "target": r.target,
                "region": r.region,
                "ok": ok,
                "reason": reason_code(r, ok, lag),
                "lag": lag,
                "height": r.block_height,
                "latency_ms": r.latency_ms,
                "error": r.error,
            }
            for r, ok, lag in run_round(config, store)
        ]
        print(json.dumps(out, indent=2))
        return

    def loop() -> None:
        while True:
            try:
                run_round(config, store)
                if config.alerts:
                    dispatch(config, store, build_status(config, store)["endpoints"])
                store.prune(config.retention_days * 86400)
            except Exception as exc:  # keep the loop alive
                print(f"round failed: {exc}", flush=True)
            time.sleep(config.interval_seconds)

    threading.Thread(target=loop, daemon=True).start()
    httpd = serve(config, store)
    print(f"status page on http://{config.listen_host}:{config.listen_port}/", flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
