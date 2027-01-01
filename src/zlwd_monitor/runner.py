"""Run one round of probes and decide which endpoints are healthy."""

from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
from statistics import median_low

from .config import Config
from .probe import ProbeResult, probe
from .store import Store


def evaluate(
    results: list[ProbeResult],
    max_lag_blocks: int,
    max_ahead_blocks: int = 10_000,
    estimate_slack_blocks: int = 24,
) -> list[tuple[ProbeResult, bool, int | None]]:
    """An endpoint is ok if reachable and close to the reference height of its own chain.

    The reference is the highest block height reported by a reachable endpoint on the same
    chain, so mainnet and testnet servers are never compared. estimatedHeight is a clock-based
    guess that runs a few blocks ahead of the real tip, so it only counts once it is more than
    estimate_slack_blocks ahead; that still catches every server being stuck at once. With three
    or more endpoints, a claim more than max_ahead_blocks above the median is left out, so one
    server reporting a nonsense height cannot make all the others look behind.
    """
    claims: dict[str | None, list[int]] = {}
    for r in results:
        if not r.reachable:
            continue
        estimate = r.estimated_height - estimate_slack_blocks if r.estimated_height else None
        heights = [h for h in (r.block_height, estimate) if h]
        if heights:
            claims.setdefault(r.chain, []).append(max(heights))
    reference: dict[str | None, int] = {}
    for chain, values in claims.items():
        if len(values) >= 3:
            limit = median_low(values) + max_ahead_blocks
            values = [v for v in values if v <= limit]
        reference[chain] = max(values)
    out = []
    for r in results:
        ref = reference.get(r.chain)
        if not r.reachable or r.block_height is None or ref is None:
            out.append((r, False, None))
            continue
        lag = ref - r.block_height
        ok = -max_ahead_blocks <= lag <= max_lag_blocks and r.block_fault is None
        out.append((r, ok, lag))
    return out


def reason_code(r: ProbeResult, ok: bool, lag: int | None) -> str:
    """Stable code saying why a probe was judged healthy or not."""
    if not r.reachable:
        return "unreachable"
    if lag is None:
        return "no_height"
    if ok:
        return "ok"
    return r.block_fault or ("behind_tip" if lag > 0 else "height_implausible")


def monitor_looks_offline(results: list[ProbeResult]) -> bool:
    """With several endpoints and none reachable, the likelier fault is our own network."""
    return len(results) >= 3 and not any(r.reachable for r in results)


def run_round(config: Config, store: Store) -> list[tuple[ProbeResult, bool, int | None]]:
    with ThreadPoolExecutor(max_workers=min(16, len(config.targets))) as pool:
        results = list(pool.map(lambda t: probe(t, config.timeout_seconds, config.check_blocks), config.targets))
    evaluated = evaluate(
        results, config.max_lag_blocks, config.max_ahead_blocks, config.estimate_slack_blocks
    )
    if monitor_looks_offline(results):
        print("no endpoint reachable: round not recorded", file=sys.stderr, flush=True)
        return evaluated
    for r, ok, lag in evaluated:
        store.record(r, ok, lag, reason_code(r, ok, lag))
    return evaluated
