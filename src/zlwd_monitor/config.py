"""Configuration loading (TOML)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Target:
    name: str
    address: str  # host:port of a lightwalletd gRPC endpoint
    region: str = "unknown"
    tls: bool = True


@dataclass(frozen=True)
class NodeSupport:
    """A node release and the mainnet block height after which it stops being supported."""

    name: str  # for example "Zebra"
    version: str  # for example "8.0.0"
    ends_after_height: int


@dataclass(frozen=True)
class Alert:
    """One opt-in alert destination."""

    name: str
    type: str = "webhook"  # "webhook" or "email"
    targets: list[str] = field(default_factory=list)  # empty means every server
    fail_after: int = 3  # unhealthy probes in a row before an outage is reported
    url: str = ""  # webhook
    to: str = ""  # email
    sender: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    username: str = ""
    password_env: str = "PHAROSWATCH_SMTP_PASSWORD"  # the password itself never goes in the file


@dataclass(frozen=True)
class Config:
    targets: list[Target]
    interval_seconds: float = 30.0
    timeout_seconds: float = 5.0
    max_lag_blocks: int = 3
    max_ahead_blocks: int = 10_000
    estimate_slack_blocks: int = 24
    db_path: str = "monitor.sqlite3"
    listen_host: str = "127.0.0.1"
    listen_port: int = 8080
    retention_days: int = 35
    node_support: list[NodeSupport] = field(default_factory=list)
    node_warning_blocks: int = 200_000  # warn this many blocks before support ends
    block_time_seconds: int = 25
    check_blocks: bool = True  # also fetch two recent blocks on every probe
    alerts: list[Alert] = field(default_factory=list)


def load_config(path: str | Path) -> Config:
    """Read a TOML config. Every problem is reported as a ValueError with a readable message."""
    try:
        raw = tomllib.loads(Path(path).read_text())
    except OSError as exc:
        raise ValueError(f"cannot read {path}: {exc.strerror}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path} is not valid TOML: {exc}") from exc
    try:
        targets = [Target(**t) for t in raw.get("targets", [])]
        support = [NodeSupport(**n) for n in raw.get("node_support", [])]
        alerts = [Alert(**a) for a in raw.get("alerts", [])]
        settings = {k: v for k, v in raw.items() if k not in ("targets", "node_support", "alerts")}
        config = Config(targets=targets, node_support=support, alerts=alerts, **settings)
    except TypeError as exc:
        raise ValueError(f"{path} has a missing or unknown setting: {exc}") from exc
    if not targets:
        raise ValueError("config needs at least one [[targets]] entry")
    names = [t.name for t in targets]
    if len(set(names)) != len(names):
        raise ValueError("target names must be unique")
    if not config.interval_seconds > 0 or not config.timeout_seconds > 0:
        raise ValueError("interval_seconds and timeout_seconds must be above 0")
    if len({a.name for a in alerts}) != len(alerts):
        raise ValueError("alert names must be unique")
    for a in alerts:
        needed = {"webhook": ("url",), "email": ("to", "sender", "smtp_host")}.get(a.type)
        if needed is None or not all(getattr(a, k) for k in needed):
            raise ValueError(f"alert {a.name!r}: use type webhook (needs url) or email (needs to, sender, smtp_host)")
        if a.fail_after < 1 or set(a.targets) - set(names):
            raise ValueError(f"alert {a.name!r}: fail_after must be 1 or more and targets must be known names")
    return config
