"""Opt-in operator alerts, sent by webhook or email.

An "outage" alert fires after `fail_after` unhealthy probes in a row and a "recovered" message
follows the first healthy one. A node end-of-support warning is sent once. An "old_branch" alert
fires when a server is on a different consensus branch from most servers on its chain, and
"branch_current" follows when it is back. What has already been sent is kept in SQLite, so a
restart does not send it again.
"""

from __future__ import annotations

import json
import os
import smtplib
import sys
import urllib.request
from collections.abc import Callable
from email.message import EmailMessage

from .config import Alert, Config
from .store import Store


def pending(config: Config, store: Store, alert: Alert, endpoints: list[dict]) -> list[dict]:
    """Events this alert should send now, given the latest status."""
    events = []
    for e in endpoints:
        name = e["name"]
        if alert.targets and name not in alert.targets:
            continue
        recent = store.recent_ok(name, alert.fail_after)
        down_key = f"{alert.name}|{name}|outage"
        if len(recent) == alert.fail_after and not any(recent) and store.alert_value(down_key) is None:
            events.append({"event": "outage", "server": name, "reason": e["reason"], "key": down_key, "value": "1"})
        elif recent[:1] == [True] and store.alert_value(down_key) is not None:
            events.append({"event": "recovered", "server": name, "reason": "ok", "key": down_key, "value": None})
        branch = e.get("consensus_branch")  # None when unreachable: that says nothing either way
        branch_key = f"{alert.name}|{name}|branch"
        if branch and e.get("branch_mismatch") and store.alert_value(branch_key) is None:
            events.append(
                {
                    "event": "old_branch",
                    "server": name,
                    "reason": f"on branch {branch}",
                    "key": branch_key,
                    "value": branch,
                }
            )
        elif branch and not e.get("branch_mismatch") and store.alert_value(branch_key) is not None:
            events.append(
                {
                    "event": "branch_current",
                    "server": name,
                    "reason": f"on branch {branch}",
                    "key": branch_key,
                    "value": None,
                }
            )
        warn_key = f"{alert.name}|{name}|node"
        rule = e.get("node_subversion")
        if e.get("node_warning") and store.alert_value(warn_key) != rule:
            events.append(
                {"event": "node_support", "server": name, "reason": e["node_warning"], "key": warn_key, "value": rule}
            )
    return events


def message(event: dict) -> str:
    return f"PharosWatch {event['event']}: {event['server']} ({event['reason']})"


def send(alert: Alert, event: dict) -> None:
    """Deliver one event. Raises on failure."""
    body = {k: event[k] for k in ("event", "server", "reason")}
    if alert.type == "webhook":
        request = urllib.request.Request(
            alert.url,
            data=json.dumps({**body, "text": message(event)}).encode(),
            headers={"Content-Type": "application/json", "User-Agent": "pharoswatch-monitor"},
        )
        with urllib.request.urlopen(request, timeout=10):
            return
    mail = EmailMessage()
    mail["Subject"], mail["From"], mail["To"] = message(event), alert.sender, alert.to
    mail.set_content(json.dumps(body, indent=2))
    with smtplib.SMTP(alert.smtp_host, alert.smtp_port, timeout=10) as smtp:
        smtp.starttls()
        if alert.username:
            smtp.login(alert.username, os.environ.get(alert.password_env, ""))
        smtp.send_message(mail)


def send_test(config: Config, name: str, deliver: Callable = send) -> None:
    """Send one clearly labelled test event to the named alert. Raises ValueError or the send error."""
    for alert in config.alerts:
        if alert.name == name:
            deliver(alert, {"event": "test", "server": "none", "reason": "test alert, nothing is wrong"})
            return
    raise ValueError(f"no alert named {name!r} in the config")


def dispatch(config: Config, store: Store, endpoints: list[dict], deliver: Callable = send) -> list[dict]:
    """Send pending events. A failed delivery is not marked as sent, so it is retried next round."""
    sent = []
    for alert in config.alerts:
        for event in pending(config, store, alert, endpoints):
            try:
                deliver(alert, event)
            except Exception as exc:  # never log the URL: webhook URLs are secrets
                print(f"alert {alert.name} failed: {type(exc).__name__}", file=sys.stderr, flush=True)
                continue
            store.set_alert_value(event["key"], event["value"])
            sent.append(event)
    return sent
