"""SQLite storage for probe results and uptime maths."""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import closing

from .probe import ProbeResult

SCHEMA = """
CREATE TABLE IF NOT EXISTS probes (
    ts REAL NOT NULL,
    target TEXT NOT NULL,
    region TEXT NOT NULL,
    ok INTEGER NOT NULL,
    reachable INTEGER NOT NULL,
    latency_ms REAL,
    block_height INTEGER,
    lag INTEGER,
    chain TEXT,
    version TEXT,
    error TEXT,
    consensus_branch TEXT,
    upgrade_name TEXT,
    upgrade_height INTEGER,
    protocol_version TEXT,
    node_subversion TEXT,
    reason TEXT
);
CREATE INDEX IF NOT EXISTS probes_target_ts ON probes(target, ts);
CREATE TABLE IF NOT EXISTS alerts_sent (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class Store:
    def __init__(self, path: str):
        self._path = path
        self._lock = threading.Lock()
        with closing(self._connect()) as db:
            db.executescript(SCHEMA)
            existing = {row["name"] for row in db.execute("PRAGMA table_info(probes)")}
            for col, typ in (
                ("consensus_branch", "TEXT"),
                ("upgrade_name", "TEXT"),
                ("upgrade_height", "INTEGER"),
                ("protocol_version", "TEXT"),
                ("node_subversion", "TEXT"),
                ("reason", "TEXT"),
            ):
                if col not in existing:  # migrate older databases
                    db.execute(f"ALTER TABLE probes ADD COLUMN {col} {typ}")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def record(self, r: ProbeResult, ok: bool, lag: int | None, reason: str | None = None) -> None:
        with self._lock, closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO probes (ts, target, region, ok, reachable, latency_ms, block_height, lag, "
                "chain, version, error, consensus_branch, upgrade_name, "
                "upgrade_height, protocol_version, node_subversion, reason) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    r.ts,
                    r.target,
                    r.region,
                    int(ok),
                    int(r.reachable),
                    r.latency_ms,
                    r.block_height,
                    lag,
                    r.chain,
                    r.version,
                    r.error,
                    r.consensus_branch,
                    r.upgrade_name,
                    r.upgrade_height,
                    r.protocol_version,
                    r.node_subversion,
                    reason,
                ),
            )

    def uptime(self, target: str, window_seconds: float, now: float | None = None) -> float | None:
        """Fraction of probes in the window that were ok, or None if no data."""
        since = (now if now is not None else time.time()) - window_seconds
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(ok), 0) AS good FROM probes WHERE target=? AND ts>=?",
                (target, since),
            ).fetchone()
        return None if row["n"] == 0 else row["good"] / row["n"]

    def history(self, target: str, window_seconds: float, now: float | None = None) -> list[dict]:
        """Probes for one target in the window, oldest first."""
        since = (now if now is not None else time.time()) - window_seconds
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT ts, ok, reason, lag, block_height, latency_ms FROM probes WHERE target=? AND ts>=? ORDER BY ts",
                (target, since),
            ).fetchall()
        return [{**dict(row), "ok": bool(row["ok"])} for row in rows]

    def latest(self, target: str) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM probes WHERE target=? ORDER BY ts DESC LIMIT 1", (target,)).fetchone()
        return dict(row) if row else None

    def p50_latency_ms(self, target: str, window_seconds: float, now: float | None = None) -> float | None:
        since = (now if now is not None else time.time()) - window_seconds
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT latency_ms FROM probes WHERE target=? AND ts>=? AND latency_ms IS NOT NULL ORDER BY latency_ms",
                (target, since),
            ).fetchall()
        if not rows:
            return None
        return rows[len(rows) // 2]["latency_ms"]

    def recent_ok(self, target: str, count: int) -> list[bool]:
        """Health of the last `count` probes, newest first."""
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT ok FROM probes WHERE target=? ORDER BY ts DESC LIMIT ?", (target, count)
            ).fetchall()
        return [bool(row["ok"]) for row in rows]

    def alert_value(self, key: str) -> str | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT value FROM alerts_sent WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    def set_alert_value(self, key: str, value: str | None) -> None:
        with self._lock, closing(self._connect()) as db, db:
            if value is None:
                db.execute("DELETE FROM alerts_sent WHERE key=?", (key,))
            else:
                db.execute("INSERT OR REPLACE INTO alerts_sent (key, value) VALUES (?,?)", (key, value))

    def backup(self, destination: str) -> int:
        """Copy the live database, check the copy and return how many probes it holds."""
        with closing(self._connect()) as src, closing(sqlite3.connect(destination)) as dst:
            src.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("backup failed the integrity check")
            return dst.execute("SELECT COUNT(*) FROM probes").fetchone()[0]

    def prune(self, older_than_seconds: float) -> None:
        with self._lock, closing(self._connect()) as db, db:
            db.execute("DELETE FROM probes WHERE ts < ?", (time.time() - older_than_seconds,))
