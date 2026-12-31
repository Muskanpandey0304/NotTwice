"""Telling a person when an action starts to wait for them."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, ClassVar

import pytest

from nottwice.adapters.alerts import from_environment, webhook
from nottwice.adapters.functions import GuardedTools
from nottwice.cli import main
from nottwice.core import Alert, Blind, Guard, Journal, Keyed

from .fakes import FakeClock, FakeServer

SMS = {"customer": "C1", "template": "delay", "body": "Your order is late, sorry"}


def make_guard(
    alerts: list[Alert], events: list[tuple[str, dict[str, Any]]]
) -> tuple[Guard, FakeServer]:
    clock = FakeClock()
    server = FakeServer(clock)
    guard = Guard(
        journal=Journal(),
        transport=server,
        contracts={
            "sms": Blind(identify=("customer", "template")),
            "pay": Keyed(identify=("order",), max_attempts=2),
        },
        clock=clock,
        scope="run1",
        session="s0",
        on_needs_human=alerts.append,
        on_event=lambda kind, data: events.append((kind, data)),
    )
    return guard, server


def test_an_action_that_needs_a_person_raises_one_alert() -> None:
    alerts: list[Alert] = []
    guard, server = make_guard(alerts, [])
    server.outcomes = ["lost_reply"]
    receipt = guard.call("sms", SMS)
    assert receipt.status == "needs_human"
    guard.call("sms", SMS, turn=1)  # asking again changes nothing, and alerts nobody again
    (alert,) = alerts
    assert alert.action_id == receipt.action_id
    assert alert.action == "sms(customer=C1, template=delay)"  # not the message body
    assert alert.task == "run1"
    assert "cannot be checked" in alert.why
    text = alert.to_dict()["text"]
    assert f"nottwice resolve {alert.action_id} --done" in text


def test_done_actions_raise_no_alert() -> None:
    alerts: list[Alert] = []
    guard, server = make_guard(alerts, [])
    server.outcomes = ["lost_reply"]
    assert guard.call("pay", {"order": "1"}).status == "done"  # the retry with its key worked
    assert alerts == []


def test_a_failing_alert_does_not_break_the_call() -> None:
    events: list[tuple[str, dict[str, Any]]] = []

    def broken(alert: Alert) -> None:
        raise RuntimeError("no network")

    guard, server = make_guard([], events)
    guard.on_needs_human = broken
    server.outcomes = ["lost_reply"]
    assert guard.call("sms", SMS).status == "needs_human"
    failed = [data for kind, data in events if kind == "guard.alert_failed"]
    assert len(failed) == 1
    assert "no network" in failed[0]["error"]


class _Inbox(BaseHTTPRequestHandler):
    received: ClassVar[list[tuple[dict[str, Any], str]]] = []

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.received.append((json.loads(body), self.headers.get("Authorization", "")))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args: Any) -> None:
        pass


@pytest.fixture
def inbox() -> Iterator[tuple[str, list[tuple[dict[str, Any], str]]]]:
    server = HTTPServer(("127.0.0.1", 0), _Inbox)
    _Inbox.received = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/hook", _Inbox.received
    server.shutdown()
    server.server_close()


def test_a_webhook_posts_the_alert(inbox: tuple[str, list[tuple[dict[str, Any], str]]]) -> None:
    url, received = inbox
    notify = webhook(url, {"Authorization": "Bearer t"})
    alert = Alert(action_id="a1", action="sms(customer=C1)", why="lost", task="run1", at=5.0)
    notify(alert)
    for thread in threading.enumerate():
        if thread.name == "nottwice-alert":
            thread.join(timeout=10)
    ((body, auth),) = received
    assert body == alert.to_dict()
    assert auth == "Bearer t"


def test_a_webhook_that_cannot_be_reached_is_only_logged(caplog: pytest.LogCaptureFixture) -> None:
    notify = webhook("http://127.0.0.1:9/nobody-listens", timeout=2)
    notify(Alert(action_id="a1", action="sms()", why="lost", task="t", at=0.0))
    for thread in threading.enumerate():
        if thread.name == "nottwice-alert":
            thread.join(timeout=10)
    assert "could not send the alert for a1" in caplog.text
    assert "nobody-listens" not in caplog.text  # a webhook's URL is its secret


def test_guarded_tools_pass_alerts_on(tmp_path: Any) -> None:
    alerts: list[Alert] = []
    with GuardedTools(tmp_path / "j.db", on_needs_human=alerts.append) as tools:

        @tools.guarded(Blind(identify=("customer",)))
        def send_sms(customer: str) -> dict[str, Any]:
            raise TimeoutError("the reply was lost")

        assert tools.call("send_sms", {"customer": "C1"}).status == "needs_human"
    assert [alert.action for alert in alerts] == ["send_sms(customer=C1)"]


def test_a_webhook_url_can_come_from_the_environment() -> None:
    environ = {"HOOK": "https://hooks.example/T0/secret"}
    assert from_environment("${HOOK}", environ) == "https://hooks.example/T0/secret"
    with pytest.raises(ValueError, match="no environment variable 'MISSING'"):
        from_environment("${MISSING}", environ)
    with pytest.raises(ValueError, match="https://"):
        webhook("hooks.example/T0")


@pytest.mark.parametrize(
    ("given", "said"),
    [
        (["--alert-header", "A: b"], "--alert-header needs --alert-url"),
        (["--alert-url", "${NOT_SET_ANYWHERE}"], "--alert-url: no environment variable"),
        (["--alert-url", "ftp://x"], "--alert-url: a webhook URL starts with"),
    ],
)
def test_the_proxy_says_what_is_wrong_with_an_alert_url(
    given: list[str], said: str, capsys: pytest.CaptureFixture[str]
) -> None:
    pytest.importorskip("mcp")
    command = ["mcp-proxy", "--contracts", "contracts.toml", *given, "--", "server"]
    assert main(command) == 2
    assert said in capsys.readouterr().err
