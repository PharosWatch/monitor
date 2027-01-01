"""Rehearse a restore: back up the live database, open the copy and check nothing was lost."""

from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from .config import Config
from .server import build_history, build_status
from .store import Store


def _rows(path: str, first: int, last: int) -> list[tuple]:
    with closing(sqlite3.connect(path)) as db:
        return db.execute(
            "SELECT rowid, * FROM probes WHERE rowid BETWEEN ? AND ? ORDER BY rowid", (first, last)
        ).fetchall()


def run_drill(config: Config, store: Store, destination: str) -> dict:
    """Return a record of the drill. Raises RuntimeError if the copy cannot replace the original."""
    if Path(destination).exists():
        raise RuntimeError(f"{destination} already exists; choose a new file")
    started = time.time()
    count = store.backup(destination)
    if count == 0:
        raise RuntimeError("there are no probes to restore yet")
    with closing(sqlite3.connect(destination)) as db:
        first, last = db.execute("SELECT MIN(rowid), MAX(rowid) FROM probes").fetchone()
        newest = db.execute("SELECT MAX(ts) FROM probes").fetchone()[0]
    # Compare by rowid, so probes recorded while the drill runs do not count as differences
    if _rows(config.db_path, first, last) != _rows(destination, first, last):
        raise RuntimeError("the restored copy differs from the live database")

    restored_config = replace(config, db_path=destination)
    restored = Store(destination)
    status = build_status(restored_config, restored)
    with_data = [e["name"] for e in status["endpoints"] if e["last_checked"] is not None]
    for name in with_data:
        history = build_history(restored_config, restored, f"name={name}&hours={config.retention_days * 24}")
        if not history or not history["probes"]:
            # only possible if every probe of this server is older than the retention window
            raise RuntimeError(f"no history for {name} from the restored copy")
    return {
        "drill_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)),
        "probes": count,
        "newest_probe_age_seconds": round(started - newest, 1),
        "servers_with_data": len(with_data),
        "servers_configured": len(config.targets),
        "duration_seconds": round(time.time() - started, 3),
        "result": "pass",
    }
