import json
import threading
import time
import urllib.request

import pytest

from tests import fake_server
from zlwd_monitor import server as server_module
from zlwd_monitor.config import Alert, Config, Target, load_config
from zlwd_monitor.probe import ProbeResult, probe
from zlwd_monitor.runner import evaluate, reason_code, run_round
from zlwd_monitor.server import build_status, render_html, serve
from zlwd_monitor.store import Store


@pytest.fixture
def servers():
    started = []

    def make(height, **kw):
        s, addr = fake_server.start(height, **kw)
        started.append(s)
        return addr

    yield make
    for s in started:
        s.stop(0)


def test_probe_ok(servers):
    addr = servers(1000)
    r = probe(Target("a", addr, "eu", tls=False), timeout=3)
    assert r.reachable and r.block_height == 1000 and r.chain == "main" and r.latency_ms > 0


def test_probe_captures_upgrade_info(servers):
    r = probe(Target("a", servers(1000), "eu", tls=False), timeout=3)
    assert r.upgrade_name == "NU8"
    assert r.upgrade_height == 3685000
    assert r.consensus_branch == "4dec4df0"
    assert r.protocol_version == "v0.4.0"
    assert r.node_subversion == "/Zebra:8.0.1/"


def test_probe_unreachable():
    r = probe(Target("a", "127.0.0.1:1", "eu", tls=False), timeout=1)
    assert not r.reachable and r.error


def test_probe_backend_down(servers):
    addr = servers(1000, fail=True)
    r = probe(Target("a", addr, "eu", tls=False), timeout=3)
    assert not r.reachable and "UNAVAILABLE" in r.error


def test_lag_marks_endpoint_unhealthy(servers):
    cfg = Config(
        targets=[
            Target("fresh", servers(1000), "eu", False),
            Target("stale", servers(990), "asia", False),
        ],
        max_lag_blocks=3,
        timeout_seconds=3,
    )
    res = {r.target: (ok, lag) for r, ok, lag in evaluate([probe(t, 3) for t in cfg.targets], 3)}
    assert res["fresh"] == (True, 0)
    assert res["stale"] == (False, 10)


def test_all_unreachable_is_not_ok():
    r = probe(Target("a", "127.0.0.1:1", "eu", False), timeout=1)
    assert evaluate([r], 3)[0][1] is False


def test_store_uptime_and_status(servers, tmp_path):
    cfg = Config(
        targets=[
            Target("good", servers(500), "eu", False),
            Target("dead", "127.0.0.1:1", "us", False),
        ],
        timeout_seconds=1,
        db_path=str(tmp_path / "t.db"),
    )
    store = Store(cfg.db_path)
    for _ in range(3):
        run_round(cfg, store)
    assert store.uptime("good", 3600) == 1.0
    assert store.uptime("dead", 3600) == 0.0
    assert store.uptime("missing", 3600) is None
    status = build_status(cfg, store)
    by = {e["name"]: e for e in status["endpoints"]}
    assert by["good"]["ok"] is True and by["dead"]["ok"] is False
    page = render_html(status)
    assert "UP" in page and "DOWN" in page


def test_http_api(servers, tmp_path):
    cfg = Config(
        targets=[Target("good", servers(7), "eu", False)],
        db_path=str(tmp_path / "t.db"),
        listen_port=0,
        timeout_seconds=2,
    )
    store = Store(cfg.db_path)
    run_round(cfg, store)
    httpd = serve(cfg, store)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    data = json.load(urllib.request.urlopen(base + "/api/status"))
    assert data["endpoints"][0]["block_height"] == 7
    assert urllib.request.urlopen(base + "/healthz").read() == b"ok"
    metrics = urllib.request.urlopen(base + "/metrics").read().decode()
    assert 'zlwd_up{name="good",region="eu"} 1' in metrics
    assert 'zlwd_block_height{name="good",region="eu"} 7' in metrics
    assert b"<table>" in urllib.request.urlopen(base + "/").read()
    httpd.shutdown()


def test_config_validation(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("")
    with pytest.raises(ValueError):
        load_config(p)
    p.write_text('[[targets]]\nname="a"\naddress="x:1"\n[[targets]]\nname="a"\naddress="y:1"\n')
    with pytest.raises(ValueError):
        load_config(p)


def test_chains_are_not_compared(servers):
    main = probe(Target("m", servers(3_000_000), "eu", tls=False), timeout=3)
    test = probe(Target("t", servers(4_000_000, chain="test"), "eu", tls=False), timeout=3)
    out = {r.target: (ok, lag) for r, ok, lag in evaluate([main, test], 3)}
    assert out[main.target] == (True, 0)
    assert out[test.target] == (True, 0)


def test_branch_mismatch_flagged():
    from zlwd_monitor.server import _flag_branch_mismatch

    eps = [
        {"ok": True, "chain": "main", "consensus_branch": "aa"},
        {"ok": True, "chain": "main", "consensus_branch": "aa"},
        {"ok": True, "chain": "main", "consensus_branch": "bb"},
    ]
    _flag_branch_mismatch(eps)
    assert [e["branch_mismatch"] for e in eps] == [False, False, True]


def test_html_shows_height_and_old_branch():
    status = {
        "max_lag_blocks": 3,
        "endpoints": [
            {
                "name": "a",
                "region": "r",
                "ok": True,
                "block_height": 12345,
                "lag_blocks": 0,
                "latency_ms": 10.0,
                "branch_mismatch": True,
                "uptime": {"24h": 1.0, "7d": 1.0, "30d": 1.0},
            },
        ],
    }
    page = render_html(status)
    assert "12345" in page and "old branch" in page


def test_node_support_warning():
    from zlwd_monitor.config import NodeSupport
    from zlwd_monitor.server import _flag_node_support, _summary

    cfg = Config(targets=[], node_support=[NodeSupport("Zebra", "8.0.0", 3_777_123)])
    eps = [
        {"chain": "main", "block_height": 3_687_000, "node_subversion": "/Zebra:8.0.0/", "ok": True},
        {"chain": "main", "block_height": 3_687_000, "node_subversion": "/Zebra:8.0.1/", "ok": True},
        {"chain": "test", "block_height": 4_000_000, "node_subversion": "/Zebra:8.0.0/", "ok": True},
    ]
    _flag_node_support(eps, cfg)
    assert eps[0]["node_warning"] and "26 days" in eps[0]["node_warning"]
    assert eps[1]["node_warning"] is None
    assert eps[2]["node_warning"] is None  # testnet is not covered by mainnet dates
    assert _summary(eps)["node_warnings"] == 1

    late = [{"chain": "main", "block_height": 3_800_000, "node_subversion": "/Zebra:8.0.0/", "ok": True}]
    _flag_node_support(late, cfg)
    assert "past its support end" in late[0]["node_warning"]


def test_node_support_loaded_from_config(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text(
        '[[targets]]\nname="a"\naddress="h:1"\n[[node_support]]\nname="Zebra"\nversion="8.0.0"\nends_after_height=3777123\n'
    )
    assert load_config(f).node_support[0].ends_after_height == 3777123


def _result(name, height, reachable=True):
    return ProbeResult(name, "eu", 0.0, reachable, block_height=height, chain="main" if reachable else None)


def test_nonsense_height_does_not_make_others_stale():
    out = evaluate([_result("a", 1000), _result("b", 1000), _result("liar", 5_000_000)], 3)
    assert [reason_code(*row) for row in out] == ["ok", "ok", "height_implausible"]


def test_stuck_majority_is_still_detected():
    out = evaluate([_result("fresh", 3000), _result("s1", 700), _result("s2", 700)], 3)
    assert [reason_code(*row) for row in out] == ["ok", "behind_tip", "behind_tip"]


def test_monitor_outage_is_not_recorded(tmp_path):
    cfg = Config(
        targets=[Target(n, "127.0.0.1:1", "eu", False) for n in "abc"],
        timeout_seconds=1,
        db_path=str(tmp_path / "t.db"),
    )
    store = Store(cfg.db_path)
    run_round(cfg, store)
    assert store.uptime("a", 3600) is None


def test_reason_is_in_status(servers, tmp_path):
    cfg = Config(
        targets=[Target("good", servers(500), "eu", False), Target("dead", "127.0.0.1:1", "us", False)],
        timeout_seconds=1,
        db_path=str(tmp_path / "t.db"),
    )
    store = Store(cfg.db_path)
    run_round(cfg, store)
    by = {e["name"]: e["reason"] for e in build_status(cfg, store)["endpoints"]}
    assert by == {"good": "ok", "dead": "unreachable"}


def test_history(servers, tmp_path):
    from zlwd_monitor.server import build_history

    cfg = Config(targets=[Target("good", servers(500), "eu", False)], db_path=str(tmp_path / "t.db"))
    store = Store(cfg.db_path)
    run_round(cfg, store)
    run_round(cfg, store)
    probes = build_history(cfg, store, "name=good&hours=1")["probes"]
    assert len(probes) == 2 and probes[0]["ts"] <= probes[1]["ts"]
    assert probes[0]["ok"] is True and probes[0]["reason"] == "ok"
    assert build_history(cfg, store, "name=nobody") is None
    assert build_history(cfg, store, "name=good&hours=abc") is None
    assert build_history(cfg, store, "name=good&hours=nan") is None


def test_readiness_and_csv(servers, tmp_path):
    from zlwd_monitor.server import build_history, history_csv, is_ready

    cfg = Config(targets=[Target("good", servers(500), "eu", False)], db_path=str(tmp_path / "t.db"))
    store = Store(cfg.db_path)
    assert not is_ready(cfg, store)
    run_round(cfg, store)
    assert is_ready(cfg, store)
    assert not is_ready(cfg, store, now=store.latest("good")["ts"] + 3600)
    lines = history_csv(build_history(cfg, store, "name=good")).splitlines()
    assert lines[0] == "ts,ok,reason,lag,block_height,latency_ms" and len(lines) == 2


@pytest.mark.parametrize(
    "text",
    [
        "not toml [",
        'bogus=1\n[[targets]]\nname="a"\naddress="x:1"\n',
        'interval_seconds=0\n[[targets]]\nname="a"\naddress="x:1"\n',
    ],
)
def test_bad_config_is_a_value_error(tmp_path, text):
    p = tmp_path / "c.toml"
    p.write_text(text)
    with pytest.raises(ValueError):
        load_config(p)
    with pytest.raises(ValueError):
        load_config(tmp_path / "missing.toml")


@pytest.mark.parametrize(
    ("blocks", "reason"),
    [("error", "blocks_unavailable"), ("truncated", "blocks_inconsistent"), ("unlinked", "blocks_inconsistent")],
)
def test_server_at_tip_that_cannot_serve_blocks_is_unhealthy(servers, blocks, reason):
    r = probe(Target("a", servers(1000, blocks=blocks), "eu", False), timeout=3)
    ((r, ok, lag),) = evaluate([r], 3)
    assert r.reachable and lag == 0 and not ok
    assert reason_code(r, ok, lag) == reason


def test_block_check_can_be_turned_off(servers):
    r = probe(Target("a", servers(1000, blocks="error"), "eu", False), timeout=3, blocks=False)
    assert r.block_fault is None


def test_alerts_fire_once_retry_and_recover(tmp_path):
    from zlwd_monitor.alerts import dispatch

    cfg = Config(
        targets=[Target("a", "x:1")],
        alerts=[Alert("ops", url="http://example.invalid", fail_after=3)],
        db_path=str(tmp_path / "t.db"),
    )
    store = Store(cfg.db_path)
    endpoints = [{"name": "a", "reason": "unreachable"}]
    got = []

    def deliver(alert, event):
        got.append(event["event"])

    def broken(alert, event):
        raise OSError("down")

    def record(ok, ts):
        store.record(ProbeResult("a", "eu", ts, ok), ok, None)

    record(False, 1)
    record(False, 2)
    assert dispatch(cfg, store, endpoints, deliver) == []
    record(False, 3)
    assert dispatch(cfg, store, endpoints, broken) == []
    dispatch(cfg, store, endpoints, deliver)
    record(False, 4)
    dispatch(cfg, Store(cfg.db_path), endpoints, deliver)  # a restart does not resend
    record(True, 5)
    dispatch(cfg, store, endpoints, deliver)
    assert got == ["outage", "recovered"]


def test_webhook_is_delivered():
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from zlwd_monitor.alerts import send

    bodies = []

    class Sink(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Sink)
    threading.Thread(target=httpd.handle_request, daemon=True).start()
    send(
        Alert("ops", url=f"http://127.0.0.1:{httpd.server_port}/"),
        {"event": "outage", "server": "a", "reason": "unreachable"},
    )
    httpd.server_close()
    assert bodies[0]["server"] == "a" and "outage" in bodies[0]["text"]


def test_backup_restores(tmp_path):
    store = Store(str(tmp_path / "t.db"))
    store.record(ProbeResult("a", "eu", 1.0, True), True, 0)
    copy = str(tmp_path / "copy.db")
    assert store.backup(copy) == 1
    assert Store(copy).recent_ok("a", 5) == [True]


def _endpoint(branch, mismatch):
    return {"name": "a", "reason": "ok", "consensus_branch": branch, "branch_mismatch": mismatch}


def test_old_branch_alert_raises_and_clears(tmp_path):
    from zlwd_monitor.alerts import dispatch

    cfg = Config(targets=[Target("a", "a:1")], alerts=[Alert("ops", url="http://example.invalid")])
    store = Store(str(tmp_path / "b.sqlite3"))

    def events(endpoint):
        return [e["event"] for e in dispatch(cfg, store, [endpoint], deliver=lambda *_: None)]

    assert events(_endpoint("old", True)) == ["old_branch"]
    assert events(_endpoint("old", True)) == []
    assert events(_endpoint(None, False)) == []  # unreachable: not proof it caught up
    assert events(_endpoint("new", False)) == ["branch_current"]
    assert events(_endpoint("new", False)) == []


def test_send_test_alert():
    from zlwd_monitor.alerts import send_test

    cfg = Config(targets=[Target("a", "a:1")], alerts=[Alert("ops", url="http://example.invalid")])
    seen = []
    send_test(cfg, "ops", deliver=lambda alert, event: seen.append((alert.name, event["event"])))
    assert seen == [("ops", "test")]
    with pytest.raises(ValueError, match="no alert named"):
        send_test(cfg, "other", deliver=lambda *_: None)


def test_restore_drill(servers, tmp_path):
    from zlwd_monitor.drill import run_drill

    cfg = Config(targets=[Target("a", servers(1000), "eu", False)], db_path=str(tmp_path / "live.sqlite3"))
    store = Store(cfg.db_path)
    with pytest.raises(RuntimeError, match="no probes"):
        run_drill(cfg, store, str(tmp_path / "empty.sqlite3"))
    run_round(cfg, store)
    record = run_drill(cfg, store, str(tmp_path / "copy.sqlite3"))
    assert record["result"] == "pass" and record["probes"] == 1 and record["servers_with_data"] == 1
    with pytest.raises(RuntimeError, match="already exists"):
        run_drill(cfg, store, str(tmp_path / "copy.sqlite3"))


def test_report_shows_gaps_and_outages(tmp_path):
    from zlwd_monitor.report import build_report

    cfg = Config(targets=[Target("a", "a:1"), Target("silent", "b:1")], interval_seconds=60)
    store = Store(str(tmp_path / "r.sqlite3"))
    now = time.time()
    for age, ok in ((600, True), (540, False), (480, False), (60, True)):  # nothing for 7 minutes
        store.record(ProbeResult("a", "eu", now - age, True), ok, 0)
    servers = build_report(cfg, store, now)["servers"]
    assert servers["silent"] is None
    a = servers["a"]
    assert a["probes"] == 4 and a["longest_unhealthy_probes"] == 2 and a["largest_gap_seconds"] == 420
    assert a["coverage"] == 0.4 and a["healthy"] == 0.5


def test_estimated_height_slightly_ahead_is_not_lag():
    results = [ProbeResult(n, "r", 0.0, True, chain="main", block_height=1000, estimated_height=1005) for n in "abc"]
    assert [(ok, lag) for _, ok, lag in evaluate(results, 3)] == [(True, 0)] * 3


def test_all_servers_stuck_is_still_caught_by_the_estimate():
    results = [ProbeResult(n, "r", 0.0, True, chain="main", block_height=1000, estimated_height=1100) for n in "abc"]
    assert [(ok, lag) for _, ok, lag in evaluate(results, 3)] == [(False, 76)] * 3


def test_status_is_cached_between_requests(monkeypatch):
    calls = []
    monkeypatch.setattr(server_module, "build_status", lambda config, store: calls.append(1) or {"n": len(calls)})
    get = server_module.cached_status(None, None, ttl=60)
    assert (get(), get()) == ({"n": 1}, {"n": 1})
    fresh = server_module.cached_status(None, None, ttl=0)
    assert fresh() != fresh()
