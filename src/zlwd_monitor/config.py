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
class Config:
    targets: list[Target]
    interval_seconds: float = 30.0
    timeout_seconds: float = 5.0
    max_lag_blocks: int = 3
    max_ahead_blocks: int = 10_000
    db_path: str = "monitor.sqlite3"
    listen_host: str = "127.0.0.1"
    listen_port: int = 8080
    retention_days: int = 35
    node_support: list[NodeSupport] = field(default_factory=list)
    node_warning_blocks: int = 200_000  # warn this many blocks before support ends
    block_time_seconds: int = 25
    check_blocks: bool = True  # also fetch two recent blocks on every probe


def load_config(path: str | Path) -> Config:
    raw = tomllib.loads(Path(path).read_text())
    targets = [Target(**t) for t in raw.get("targets", [])]
    if not targets:
        raise ValueError("config needs at least one [[targets]] entry")
    names = [t.name for t in targets]
    if len(set(names)) != len(names):
        raise ValueError("target names must be unique")
    support = [NodeSupport(**n) for n in raw.get("node_support", [])]
    settings = {k: v for k, v in raw.items() if k not in ("targets", "node_support")}
    return Config(targets=targets, node_support=support, **settings)
