"""Run one round of probes and decide which endpoints are healthy."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from .config import Config
from .probe import ProbeResult, probe
from .store import Store


def evaluate(results: list[ProbeResult], max_lag_blocks: int) -> list[tuple[ProbeResult, bool, int | None]]:
    """An endpoint is ok if reachable and within max_lag_blocks of the best height on its own chain.

    The reference height is the highest block height (or estimatedHeight) reported by any
    reachable endpoint on the same chain, so mainnet and testnet servers are never compared.
    """
    reference: dict[str | None, int] = {}
    for r in results:
        if not r.reachable:
            continue
        for h in (r.block_height, r.estimated_height):
            if h:
                reference[r.chain] = max(reference.get(r.chain, 0), h)
    out = []
    for r in results:
        ref = reference.get(r.chain)
        if not r.reachable or r.block_height is None or ref is None:
            out.append((r, False, None))
            continue
        lag = ref - r.block_height
        out.append((r, lag <= max_lag_blocks, lag))
    return out


def run_round(config: Config, store: Store) -> list[tuple[ProbeResult, bool, int | None]]:
    with ThreadPoolExecutor(max_workers=min(16, len(config.targets))) as pool:
        results = list(pool.map(lambda t: probe(t, config.timeout_seconds), config.targets))
    evaluated = evaluate(results, config.max_lag_blocks)
    for r, ok, lag in evaluated:
        store.record(r, ok, lag)
    return evaluated
