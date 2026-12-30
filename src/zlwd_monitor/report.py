"""Summarise the stored probes: how much data there is, where the gaps are and how long outages lasted."""

from __future__ import annotations

import time

from .config import Config
from .store import Store


def _utc(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def summarise(probes: list[dict], interval: float) -> dict:
    """Figures for one server from its probes, oldest first."""
    gaps = [b["ts"] - a["ts"] for a, b in zip(probes, probes[1:], strict=False)]
    longest = run = 0
    for p in probes:
        run = 0 if p["ok"] else run + 1
        longest = max(longest, run)
    span = probes[-1]["ts"] - probes[0]["ts"]
    return {
        "first": _utc(probes[0]["ts"]),
        "latest": _utc(probes[-1]["ts"]),
        "days": round(span / 86400, 2),
        "probes": len(probes),
        # share of expected rounds that were recorded; below 1 means the monitor was not running
        "coverage": round(min(1.0, len(probes) / (span / interval + 1)), 3),
        "largest_gap_seconds": round(max(gaps, default=0)),
        "healthy": round(sum(p["ok"] for p in probes) / len(probes), 4),
        "longest_unhealthy_probes": longest,
    }


def build_report(config: Config, store: Store, now: float | None = None) -> dict:
    now = now if now is not None else time.time()
    window = config.retention_days * 86400
    servers = {}
    for t in config.targets:
        probes = store.history(t.name, window, now)
        servers[t.name] = summarise(probes, config.interval_seconds) if probes else None
    return {
        "generated": _utc(now),
        "interval_seconds": config.interval_seconds,
        "retention_days": config.retention_days,
        "servers": servers,
    }
