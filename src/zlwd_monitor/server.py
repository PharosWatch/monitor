"""Read-only HTTP status page and JSON API."""

from __future__ import annotations

import csv
import html
import io
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from .config import Config
from .store import Store

DAY = 86400.0
WINDOWS = {"24h": DAY, "7d": 7 * DAY, "30d": 30 * DAY}
CACHE_SECONDS = 10.0


def _flag_branch_mismatch(endpoints: list[dict]) -> None:
    """Mark endpoints whose consensus branch differs from the most common one on the same chain.

    A server on an older branch has not moved to the current network upgrade and will not
    follow the chain, even though it may answer requests normally.
    """
    by_chain: dict[str | None, dict[str, int]] = {}
    for e in endpoints:
        if e["ok"] is not None and e["consensus_branch"]:
            counts = by_chain.setdefault(e["chain"], {})
            counts[e["consensus_branch"]] = counts.get(e["consensus_branch"], 0) + 1
    for e in endpoints:
        counts = by_chain.get(e["chain"], {})
        majority = max(counts, key=counts.get) if counts else None
        e["branch_mismatch"] = bool(e["consensus_branch"] and majority and e["consensus_branch"] != majority)


_SUBVERSION = re.compile(r"^/?([A-Za-z]+):([^/]+)/?$")


def _flag_node_support(endpoints: list[dict], config: Config) -> None:
    """Warn when an endpoint's node release is near, or past, its end of support.

    Support dates come from the config (`[[node_support]]`), not from this code, so they can be
    corrected without a release. The tip is the highest height seen on the same chain.
    """
    tips: dict[str | None, int] = {}
    for e in endpoints:
        if e["block_height"]:
            tips[e["chain"]] = max(tips.get(e["chain"], 0), e["block_height"])
    for e in endpoints:
        e["node_warning"] = None
        e["node_support_blocks_left"] = None
        m = _SUBVERSION.match(e.get("node_subversion") or "")
        tip = tips.get(e["chain"])
        if not m or tip is None or e["chain"] != "main":
            continue
        for rule in config.node_support:
            if rule.name.lower() == m.group(1).lower() and rule.version == m.group(2):
                left = rule.ends_after_height - tip
                e["node_support_blocks_left"] = left
                days = max(left, 0) * config.block_time_seconds / 86400
                if left < 0:
                    e["node_warning"] = f"{m.group(1)} {rule.version} is past its support end"
                elif left <= config.node_warning_blocks:
                    e["node_warning"] = f"{m.group(1)} {rule.version} support ends in about {days:.0f} days"


def _summary(endpoints: list[dict]) -> dict:
    return {
        "total": len(endpoints),
        "up": sum(1 for e in endpoints if e["ok"] is True),
        "down": sum(1 for e in endpoints if e["ok"] is False),
        "old_branch": sum(1 for e in endpoints if e.get("branch_mismatch")),
        "node_warnings": sum(1 for e in endpoints if e.get("node_warning")),
    }


def build_status(config: Config, store: Store, now: float | None = None) -> dict:
    now = now if now is not None else time.time()
    endpoints = []
    for t in config.targets:
        last = store.latest(t.name)
        endpoints.append(
            {
                "name": t.name,
                "region": t.region,
                "address": t.address,
                "ok": bool(last["ok"]) if last else None,
                "last_checked": last["ts"] if last else None,
                "block_height": last["block_height"] if last else None,
                "lag_blocks": last["lag"] if last else None,
                "latency_ms": last["latency_ms"] if last else None,
                "chain": last["chain"] if last else None,
                "version": last["version"] if last else None,
                "consensus_branch": last["consensus_branch"] if last else None,
                "upgrade_name": last["upgrade_name"] if last else None,
                "upgrade_height": last["upgrade_height"] if last else None,
                "protocol_version": last["protocol_version"] if last else None,
                "node_subversion": last["node_subversion"] if last else None,
                "error": last["error"] if last else None,
                "reason": last["reason"] if last else None,
                "p50_latency_ms_24h": store.p50_latency_ms(t.name, DAY, now),
                "uptime": {k: store.uptime(t.name, v, now) for k, v in WINDOWS.items()},
            }
        )
    _flag_branch_mismatch(endpoints)
    _flag_node_support(endpoints, config)
    return {
        "summary": _summary(endpoints),
        "generated_at": now,
        "max_lag_blocks": config.max_lag_blocks,
        "endpoints": endpoints,
    }


def build_history(config: Config, store: Store, query: str) -> dict | None:
    """History for `name=X&hours=N`, or None if the name is unknown or hours is not a number."""
    params = parse_qs(query)
    name = params.get("name", [""])[0]
    try:
        hours = float(params.get("hours", ["24"])[0])
    except ValueError:
        return None
    if name not in {t.name for t in config.targets} or not hours > 0:
        return None
    hours = min(hours, config.retention_days * 24)
    return {"name": name, "hours": hours, "probes": store.history(name, hours * 3600)}


def is_ready(config: Config, store: Store, now: float | None = None) -> bool:
    """True when some server has been probed within the last three intervals."""
    now = now if now is not None else time.time()
    latest = [store.latest(t.name) for t in config.targets]
    limit = 3 * config.interval_seconds + config.timeout_seconds
    return any(row and now - row["ts"] <= limit for row in latest)


def history_csv(history: dict) -> str:
    out = io.StringIO()
    fields = ["ts", "ok", "reason", "lag", "block_height", "latency_ms"]
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(history["probes"])
    return out.getvalue()


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:.2f}%"


def render_html(status: dict) -> str:
    rows = []
    for e in status["endpoints"]:
        state = {True: "UP", False: "DOWN", None: "no data"}[e["ok"]]
        cls = {True: "up", False: "down", None: "nodata"}[e["ok"]]
        old_branch = " (old branch)" if e.get("branch_mismatch") else ""
        warn = f" <b>{html.escape(e['node_warning'])}</b>" if e.get("node_warning") else ""
        lat = "n/a" if e["latency_ms"] is None else f"{e['latency_ms']:.0f} ms"
        rows.append(
            "<tr>"
            f"<td>{html.escape(e['name'])}</td><td>{html.escape(e['region'])}</td>"
            f"<td class='{cls}'>{state}{old_branch}</td>"
            f"<td>{html.escape(str(e['block_height'] or 'n/a'))}</td>"
            f"<td>{html.escape(str(e['lag_blocks'] if e['lag_blocks'] is not None else 'n/a'))}</td>"
            f"<td>{lat}</td>"
            f"<td>{html.escape(str(e.get('node_subversion') or 'n/a'))}{warn}</td>"
            f"<td>{html.escape(str(e.get('upgrade_name') or 'none'))}"
            f"{' @ ' + str(e['upgrade_height']) if e.get('upgrade_height') else ''}</td>"
            f"<td>{_pct(e['uptime']['24h'])}</td><td>{_pct(e['uptime']['7d'])}</td><td>{_pct(e['uptime']['30d'])}</td>"
            "</tr>"
        )
    return (
        "<!doctype html><meta charset='utf-8'><title>Zcash light-client endpoints</title>"
        "<style>body{font:15px system-ui;margin:2rem}table{border-collapse:collapse}"
        "td,th{border:1px solid #ccc;padding:.4rem .7rem;text-align:left}"
        ".up{color:#0a7a2f;font-weight:600}.down{color:#b00020;font-weight:600}.nodata{color:#666}</style>"
        "<h1>Zcash light-client endpoints</h1>"
        "<table><tr><th>Name</th><th>Region</th><th>State</th><th>Height</th><th>Lag</th>"
        "<th>Latency</th><th>Node</th><th>Next upgrade</th>"
        "<th>24h</th><th>7d</th><th>30d</th></tr>" + "".join(rows) + "</table>"
        f"<p>Healthy means reachable and within {status['max_lag_blocks']} blocks of the highest height seen.</p>"
    )


def render_metrics(status: dict) -> str:
    """Prometheus text format, so the endpoint can be scraped by standard tooling."""
    lines = [
        "# HELP zlwd_up 1 if the endpoint is healthy (reachable and within max lag) on the last probe",
        "# TYPE zlwd_up gauge",
    ]
    for e in status["endpoints"]:
        lbl = f'name="{e["name"]}",region="{e["region"]}"'
        lines.append(f"zlwd_up{{{lbl}}} {1 if e['ok'] else 0}")
    lines += [
        "# HELP zlwd_block_height Latest block height reported",
        "# TYPE zlwd_block_height gauge",
    ]
    for e in status["endpoints"]:
        if e["block_height"] is not None:
            lines.append(f'zlwd_block_height{{name="{e["name"]}",region="{e["region"]}"}} {e["block_height"]}')
    lines += [
        "# HELP zlwd_uptime_ratio Healthy probes / all probes",
        "# TYPE zlwd_uptime_ratio gauge",
    ]
    for e in status["endpoints"]:
        for window, val in e["uptime"].items():
            if val is not None:
                lines.append(
                    f'zlwd_uptime_ratio{{name="{e["name"]}",region="{e["region"]}",window="{window}"}} {val:.6f}'
                )
    return "\n".join(lines) + "\n"


def cached_status(config: Config, store: Store, ttl: float = CACHE_SECONDS):
    """`build_status`, rebuilt at most once per `ttl` seconds however many requests arrive."""
    lock = threading.Lock()
    built_at = float("-inf")
    status: dict = {}

    def get() -> dict:
        nonlocal built_at, status
        with lock:
            if time.monotonic() - built_at >= ttl:
                status = build_status(config, store)
                built_at = time.monotonic()
            return status

    return get


def make_handler(config: Config, store: Store):
    current = cached_status(config, store)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            url = urlsplit(self.path)
            if url.path == "/readyz":
                if not is_ready(config, store):
                    self.send_error(503, "no recent probe")
                    return
                body, ctype = b"ready", "text/plain"
            elif url.path == "/api/history.csv":
                history = build_history(config, store, url.query)
                if history is None:
                    self.send_error(404)
                    return
                body, ctype = history_csv(history).encode(), "text/csv; charset=utf-8"
            elif url.path == "/api/history":
                history = build_history(config, store, url.query)
                if history is None:
                    self.send_error(404)
                    return
                body, ctype = json.dumps(history).encode(), "application/json"
            elif self.path == "/api/status":
                body, ctype = json.dumps(current()).encode(), "application/json"
            elif self.path in ("/", "/status"):
                body, ctype = (
                    render_html(current()).encode(),
                    "text/html; charset=utf-8",
                )
            elif self.path == "/metrics":
                body, ctype = (
                    render_metrics(current()).encode(),
                    "text/plain; version=0.0.4",
                )
            elif self.path == "/healthz":
                body, ctype = b"ok", "text/plain"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # keep the service quiet
            pass

    return Handler


def serve(config: Config, store: Store) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((config.listen_host, config.listen_port), make_handler(config, store))
