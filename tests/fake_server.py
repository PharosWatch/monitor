"""A fake lightwalletd gRPC server for tests."""

from concurrent import futures

import grpc

from zlwd_monitor import service_pb2, service_pb2_grpc


class FakeStreamer(service_pb2_grpc.CompactTxStreamerServicer):
    def __init__(self, height: int, chain: str = "main", fail: bool = False):
        self.height, self.chain, self.fail = height, chain, fail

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


def start(height: int, **kw):
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
    service_pb2_grpc.add_CompactTxStreamerServicer_to_server(FakeStreamer(height, **kw), server)
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    return server, f"127.0.0.1:{port}"
