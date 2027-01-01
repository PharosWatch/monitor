# monitor

[![ci](https://github.com/PharosWatch/monitor/actions/workflows/ci.yml/badge.svg)](https://github.com/PharosWatch/monitor/actions/workflows/ci.yml)

Probes Zcash light-wallet servers over gRPC on a schedule and reports which are healthy. Part of [PharosWatch](https://github.com/PharosWatch).

It calls `GetLightdInfo`, `GetLatestBlock` and, for two recent blocks, `GetBlockRange`, so a server that reports the tip but cannot serve blocks is marked unhealthy. Set `check_blocks = false` to turn that off.

## What it reports

- **State:** reachable, block height, blocks behind the highest server on the same chain, latency
- **Software:** lightwalletd version, node version, consensus branch, protocol version
- **Uptime:** over 24 hours, 7 days and 30 days
- **Warnings:** stuck chain, minority consensus branch, node near or past end of support

## Quick start

Needs Python 3.11 or newer.

```sh
make install
.venv/bin/python -m zlwd_monitor --config config.public.toml
```

Open <http://127.0.0.1:8080>. For a single round printed as JSON, add `--once`.

## Configuration

Copy `config.example.toml` and list your servers.

| Setting | Default | Meaning |
|---|---|---|
| `interval_seconds` | 30 | Time between rounds |
| `timeout_seconds` | 5 | Limit per call |
| `max_lag_blocks` | 3 | Further behind than this counts as unhealthy |
| `estimate_slack_blocks` | 24 | How far a server's `estimatedHeight` may run ahead before it counts towards the tip |
| `max_ahead_blocks` | 10000 | With 3 or more servers, a height this far above the median is ignored |
| `retention_days` | 35 | History kept |
| `db_path` | `monitor.sqlite3` | SQLite file |
| `listen_host`, `listen_port` | 127.0.0.1, 8080 | Where the status page listens |

Each `[[targets]]` entry takes `name`, `address`, `region` and `tls`. Each `[[node_support]]` entry takes `name`, `version` and `ends_after_height`.

Use an interval of 60 seconds or more for servers you do not run, and remove any server whose operator asks.

## Reason codes

Each endpoint in `/api/status` has a `reason`: `ok`, `unreachable`, `behind_tip`, `height_implausible`, `no_height`, `blocks_unavailable` or `blocks_inconsistent`.

| Reason | What it means | What to check |
|---|---|---|
| `ok` | Passed every test in the last probe | Nothing |
| `unreachable` | `GetLightdInfo` or `GetLatestBlock` failed or timed out | The service, TLS certificate, port and firewall; `error` has the gRPC message |
| `behind_tip` | More than `max_lag_blocks` behind the other servers on its chain | Whether the node is still syncing or stuck, and its software version |
| `height_implausible` | Far above the median height, so it is ignored as a reference | The network the server is on and what its node reports |
| `no_height` | Answered without a block height | The lightwalletd or indexer logs |
| `blocks_unavailable` | Reports a tip but `GetBlockRange` fails | The indexer logs for parse errors; it may be too old for the current network upgrade |
| `blocks_inconsistent` | Returned the wrong heights, or blocks that do not link | The block cache; rebuilding it may help |

To look deeper, run [lwd-conformance](https://github.com/PharosWatch/conformance) against the same address.

If there are 3 or more servers and none can be reached, the monitor assumes its own network is down and records nothing for that round.

## Alerts

Alerts are off unless you add one. Only add destinations that asked to receive them.

```toml
[[alerts]]
name = "ops"
url = "https://example.org/hook"   # webhook: receives JSON with event, server, reason, text
targets = ["zec-rocks"]            # leave out for every server
fail_after = 3                     # unhealthy probes in a row

[[alerts]]
name = "mail"
type = "email"
to = "ops@example.org"
sender = "monitor@example.org"
smtp_host = "smtp.example.org"     # STARTTLS; password comes from PHAROSWATCH_SMTP_PASSWORD
username = "monitor@example.org"
```

A `recovered` message follows an outage, and node end-of-support warnings are sent once. A server on an older consensus branch than most on its chain sends `old_branch`, then `branch_current` when it catches up. A failed delivery is retried on the next round. The webhook URL is a secret, so keep the config file private.

To check that an alert arrives, send a test message. Nothing is recorded:

```sh
.venv/bin/python -m zlwd_monitor --config config.toml --test-alert ops
```

## Backup and restore

`python -m zlwd_monitor --config config.toml --backup copy.sqlite3` copies the live database and checks the copy. To restore, stop the monitor, put the copy at `db_path` and start it again.

`--restore-drill copy.sqlite3` rehearses this without stopping anything: it backs up, opens the copy as the monitor would, compares every row with the live database, checks that status and history can be built from it, and prints a dated JSON record. `FILE` must not exist.

## Coverage report

`python -m zlwd_monitor --config config.toml --report` prints, for each server, the first and latest probe, days covered, the share of expected rounds recorded, the largest gap and the longest unhealthy run. It covers `retention_days`.

## Running on a host

[packaging/pharoswatch-monitor.service](packaging/pharoswatch-monitor.service) runs the monitor under systemd; the steps are at the top of the file.

## Load test

`.venv/bin/python scripts/loadtest.py` fills a temporary database with 14 days of made-up probes for 18 servers and times the endpoints on 127.0.0.1.

## Endpoints

| Path | Returns |
|---|---|
| `/` | HTML status page |
| `/api/status` | JSON: `summary`, `generated_at`, `max_lag_blocks`, `endpoints` |
| `/api/history?name=X&hours=24` | JSON: every probe of one server in the window |
| `/api/history.csv?name=X&hours=24` | The same history as CSV |
| `/readyz` | `ready` if a server was probed recently, otherwise 503 |
| `/metrics` | Prometheus metrics |
| `/healthz` | `ok` |

## Development

`make test`, `make lint`, `make format`. `make proto` regenerates the stubs from [zcash/lightwallet-protocol](https://github.com/zcash/lightwallet-protocol) files in `proto/`.

## Limits

One monitor sees the network from one place, and latency includes connection setup. The block check reads two recent blocks, so a server that fails only on older blocks passes here; `lwd-conformance` samples older heights.

## License

MIT
