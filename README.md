# monitor

Probes Zcash light-wallet servers over gRPC on a schedule and serves what it finds.

- **Per server:** reachable, block height, lag behind the highest block on the same chain, latency, lightwalletd version, node software (`zcashdSubversion`), consensus branch, protocol version, uptime over 24 hours, 7 days and 30 days.
- **Flags:** stuck chain (lag above `max_lag_blocks`), **old consensus branch** (differs from the majority on the same chain), **node near or past end of support** (from `[[node_support]]` in the config).
- **Outputs:** HTML page `/`, JSON `/api/status`, Prometheus `/metrics`, `/healthz`.
- **Read-only.** Calls `GetLightdInfo` and `GetLatestBlock` only.

## Run
```sh
make install
.venv/bin/python -m zlwd_monitor --config config.public.toml   # 18 public endpoints
# open http://127.0.0.1:8080  and  http://127.0.0.1:8080/api/status
make test
```
`config.public.toml` lists endpoints seen on hosh.zec.rocks on 2026-12-18. Keep `interval_seconds` at 60 or more for servers you do not run, and remove any server whose operator asks.

## `/api/status` shape
`{ summary: {total, up, down, old_branch, node_warnings}, generated_at, max_lag_blocks, endpoints: [{name, region, address, ok, last_checked, block_height, lag_blocks, latency_ms, chain, version, node_subversion, consensus_branch, upgrade_name, upgrade_height, protocol_version, branch_mismatch, node_warning, node_support_blocks_left, error, p50_latency_ms_24h, uptime: {24h, 7d, 30d}}] }`

The protocol files in `proto/` come from github.com/zcash/lightwallet-protocol; regenerate stubs with `make proto`.
