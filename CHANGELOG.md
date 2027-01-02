# Changelog

## 0.1.0 (unreleased)
- Monitor: gRPC probe, lag-based health, SQLite uptime store, status page, JSON API, Prometheus `/metrics`.
- Monitor records each server's next network upgrade (name, height, consensus branch) and protocol version; shown on the status page and `/api/status`.
- Deploy: Docker Compose for Zebra 8.0.1, lightwalletd v0.7.0 (built from source), Caddy with rate limiting.
- Docs: architecture, security plan, incident response, operations runbook, budget template, launch checklist.
- 8 tests against a fake lightwalletd server. **Not yet run against a real server; deploy files not yet run end to end.**

## Unreleased
- Add: `rpc.fastz.cash:443` and `testnet.fastz.cash:443` in `config.public.toml`, at the operator's request.
- Fix: `estimatedHeight` runs a few blocks ahead of the tip and was used as the reference, which could mark every healthy server as behind; it now has its own allowance, `estimate_slack_blocks`.
- Change: the status page, `/api/status` and `/metrics` are rebuilt at most once every 10 seconds.
- Add: `--report` (coverage, gaps, outages per server), `scripts/loadtest.py`, a systemd unit.
- Add: `old_branch` and `branch_current` alerts; `--test-alert NAME` for operators to confirm delivery.
- Add: `--restore-drill FILE` backs up, restores, verifies every row and prints a dated record.
- Add: each probe fetches two recent blocks; new reasons `blocks_unavailable` and `blocks_inconsistent`.
- Add: opt-in webhook and email alerts (outage, recovered, node end of support).
- Add: `--backup` copy with integrity check; `/readyz`; CSV history; readable config errors.
- Fix: lag is now computed per chain; a testnet server no longer makes mainnet servers look behind.
- Add: node version (`zcashdSubversion`) and old-consensus-branch flag in status, API and page.
- Add: `monitor/config.public.toml` (18 public endpoints) and `docs/FINDINGS.md` from the first live probe.
