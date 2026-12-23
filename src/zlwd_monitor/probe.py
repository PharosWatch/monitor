"""Probe one lightwalletd endpoint over gRPC."""

from __future__ import annotations

import time
from dataclasses import dataclass

import grpc

from . import service_pb2, service_pb2_grpc
from .config import Target


@dataclass
class ProbeResult:
    target: str
    region: str
    ts: float
    reachable: bool
    latency_ms: float | None = None
    block_height: int | None = None
    estimated_height: int | None = None
    chain: str | None = None
    version: str | None = None
    consensus_branch: str | None = None
    upgrade_name: str | None = None
    upgrade_height: int | None = None
    protocol_version: str | None = None
    node_subversion: str | None = None
    error: str | None = None
    block_fault: str | None = None  # "blocks_unavailable" or "blocks_inconsistent"


BLOCK_DEPTH = 10  # blocks behind the tip, to stay clear of reorgs


def check_blocks(stub, tip: int, timeout: float) -> tuple[str | None, str | None]:
    """Fetch two recent blocks, as a syncing wallet would. Returns (fault code, detail)."""
    end = tip - BLOCK_DEPTH
    if end < 2:
        return None, None
    request = service_pb2.BlockRange(start=service_pb2.BlockID(height=end - 1), end=service_pb2.BlockID(height=end))
    try:
        blocks = list(stub.GetBlockRange(request, timeout=timeout))
    except grpc.RpcError as exc:
        return "blocks_unavailable", f"GetBlockRange: {exc.code().name}: {exc.details()}"
    heights = [int(b.height) for b in blocks]
    if heights != [end - 1, end]:
        return "blocks_inconsistent", f"asked for heights {end - 1}..{end}, got {heights}"
    if blocks[1].prevHash != blocks[0].hash:
        return "blocks_inconsistent", f"block {end} does not link to block {end - 1}"
    return None, None


def probe(target: Target, timeout: float = 5.0, blocks: bool = True) -> ProbeResult:
    """Call GetLightdInfo and GetLatestBlock, then fetch recent blocks; never raises."""
    result = ProbeResult(target=target.name, region=target.region, ts=time.time(), reachable=False)
    if target.tls:
        channel = grpc.secure_channel(target.address, grpc.ssl_channel_credentials())
    else:
        channel = grpc.insecure_channel(target.address)
    try:
        stub = service_pb2_grpc.CompactTxStreamerStub(channel)
        start = time.perf_counter()
        info = stub.GetLightdInfo(service_pb2.Empty(), timeout=timeout)
        latest = stub.GetLatestBlock(service_pb2.ChainSpec(), timeout=timeout)
        result.latency_ms = (time.perf_counter() - start) * 1000.0
        result.reachable = True
        result.block_height = int(latest.height)
        result.estimated_height = int(info.estimatedHeight) or None
        result.chain = info.chainName or None
        result.version = info.version or None
        result.consensus_branch = info.consensusBranchId or None
        result.upgrade_name = info.upgradeName or None
        result.upgrade_height = int(info.upgradeHeight) or None
        result.protocol_version = info.lightwalletProtocolVersion or None
        result.node_subversion = info.zcashdSubversion or None
        if blocks:  # not counted in latency_ms
            result.block_fault, detail = check_blocks(stub, result.block_height, timeout)
            if detail:
                result.error = detail[:300]
    except grpc.RpcError as exc:
        result.error = f"{exc.code().name}: {exc.details()}"[:300]
    except Exception as exc:  # defensive: a probe must never crash the loop
        result.error = f"{type(exc).__name__}: {exc}"[:300]
    finally:
        channel.close()
    return result
