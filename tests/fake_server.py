"""A fake lightwalletd gRPC server for tests."""

from concurrent import futures

import grpc

from zlwd_monitor import compact_formats_pb2, service_pb2, service_pb2_grpc


def _hash(height: int) -> bytes:
    return height.to_bytes(32, "big")


class FakeStreamer(service_pb2_grpc.CompactTxStreamerServicer):
    def __init__(self, height: int, chain: str = "main", fail: bool = False, blocks: str = "ok"):
        self.height, self.chain, self.fail, self.blocks = height, chain, fail, blocks

    def GetLightdInfo(self, request, context):
        if self.fail:
            context.abort(grpc.StatusCode.UNAVAILABLE, "backend down")
        return service_pb2.LightdInfo(
            version="v0.test",
            chainName=self.chain,
            blockHeight=self.height,
            estimatedHeight=self.height,
            consensusBranchId="4dec4df0",
            zcashdSubversion="/Zebra:8.0.1/",
            upgradeName="NU8",
            upgradeHeight=3685000,
            lightwalletProtocolVersion="v0.4.0",
        )

    def GetLatestBlock(self, request, context):
        return service_pb2.BlockID(height=self.height)

    def GetBlockRange(self, request, context):
        if self.blocks == "error":
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "unknown transaction format")
        for h in range(request.start.height, request.end.height + 1):
            prev = 0 if self.blocks == "unlinked" else h - 1
            yield compact_formats_pb2.CompactBlock(height=h, hash=_hash(h), prevHash=_hash(prev))
            if self.blocks == "truncated":
                return


def start(height: int, **kw):
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
    service_pb2_grpc.add_CompactTxStreamerServicer_to_server(FakeStreamer(height, **kw), server)
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    return server, f"127.0.0.1:{port}"
