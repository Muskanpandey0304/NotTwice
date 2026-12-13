"""A compact, readable timeline of one run's events, for the terminal."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

LANES = {
    "model.turn": "model",
    "agent.finish": "model",
    "tool.call": "agent",
    "tool.result": "agent",
    "tool.invalid": "agent",
    "harness.retry": "harness",
    "guard.decision": "guard",
    "guard.state": "guard",
    "guard.recovered": "guard",
    "net.request": "network",
    "net.reply": "network",
    "shop.response": "shop",
    "shop.effect": "LEDGER",
    "crash": "CRASH",
    "session.start": "run",
    "session.crashed": "CRASH",
    "run.graded": "grade",
}


def _args(args: Mapping[str, Any]) -> str:
    return ", ".join(f"{k}={v}" for k, v in args.items() if k != "idempotency_key")


def describe(event: Mapping[str, Any]) -> str | None:
    kind = event["kind"]
    if kind == "model.turn":
        calls = [f"{c['name']}({_args(c['arguments'])})" for c in event.get("tool_calls", [])]
        text = str(event.get("content", "")).strip().replace("\n", " ")
        return "calls " + "; ".join(calls) if calls else f"says: {text[:80]}"
    if kind == "agent.finish":
        return f"FINISH status={event['status']}  {event.get('summary', '')}"
    if kind == "tool.result":
        result = event.get("result", {})
        status = result.get("status")
        detail = result.get("note") or result.get("message") or ""
        return f"sees {event['tool']} -> {status}  {detail}".rstrip()
    if kind == "tool.invalid":
        return f"invalid arguments for {event['tool']}: {'; '.join(event['problems'])}"
    if kind == "harness.retry":
        return f"harness retries {event['tool']} (attempt {event['attempt']})"
    if kind == "guard.decision":
        return f"{event['decision']} {event['tool']} occurrence {event['occurrence']}"
    if kind == "guard.state":
        if event.get("from") is None:
            return "commits action as SENDING before sending"
        detail = f"  ({event['detail']})" if event.get("detail") else ""
        return f"{event['from']} -> {event['to']}{detail}"
    if kind == "guard.recovered":
        return f"recovery settled {len(event['actions'])} unfinished action(s)"
    if kind == "net.request":
        fault = f"  [fault: {event['fault']}]" if event.get("fault") not in (None, "none") else ""
        return f"request {event['request_id']} {event['tool']}{fault}"
    if kind == "net.reply":
        return f"reply {event['request_id']}: {event['status']}"
    if kind == "shop.response":
        late = " (arrived late)" if event.get("late") else ""
        return f"shop answers {event['request_id']}: {event['status']}{late}"
    if kind == "shop.effect":
        fields = ", ".join(f"{k}={v}" for k, v in event["fields"].items())
        return f"EFFECT {event['tool']} {fields}"
    if kind in ("crash", "session.crashed"):
        return f"process crashed ({event.get('point', '')}); the task is started again"
    if kind == "session.start":
        return f"agent session {event['session']} starts"
    if kind == "run.graded":
        flags = f" flags={','.join(event['flags'])}" if event.get("flags") else ""
        return f"OUTCOME {event['outcome']}{flags}"
    return None


def format_timeline(events: Sequence[Mapping[str, Any]]) -> list[str]:
    lines = []
    for event in events:
        text = describe(event)
        if text is None or event["kind"] == "shop.response":  # kept short for the terminal
            continue
        lane = LANES.get(str(event["kind"]), "")
        when = "      end" if event["kind"] == "run.graded" else f"{event['t']:>8.1f}s"
        lines.append(f"  t={when}  {lane:<8} {text}")
    return lines


def plan_line(events: Sequence[Mapping[str, Any]]) -> str:
    for event in events:
        if event["kind"] == "run.start":
            return json.dumps(event.get("plan"))
    return "null"
