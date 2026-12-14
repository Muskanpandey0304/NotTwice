"""A tiny fake server and clock for testing the guard without the lab's world."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from nottwice.core import Reply


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += max(0.0, seconds)


class Crash(Exception):
    pass


class FakeServer:
    """Outcomes are queued per write call: ok, lost_reply, lost_request, error, reject, crash.

    `crash` applies the effect and then raises, like a process dying mid-call. Keys in
    `idempotency_key` are deduplicated. `find` lists the effects as lookup items, `lag`
    seconds late, and says in `as_of` how far its answer goes.
    """

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.outcomes: list[str] = []
        self.effects: list[dict[str, Any]] = []
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.keys: dict[str, dict[str, Any]] = {}
        self.lag = 0.0
        self.reports_as_of = True

    def send(self, tool: str, args: Mapping[str, Any]) -> Reply:
        self.calls.append((tool, dict(args)))
        self.clock.sleep(0.1)
        if tool == "find":
            as_of = self.clock.now() - self.lag
            items = [dict(e) for e in self.effects if e["created_at"] <= as_of]
            stamp = {"as_of": as_of} if self.reports_as_of else {}
            return Reply("ok", {"items": items, **stamp})
        outcome = self.outcomes.pop(0) if self.outcomes else "ok"
        if outcome == "lost_request":
            return Reply("timeout")
        if outcome == "reject":
            return Reply("rejected", detail="invalid")
        key = args.get("idempotency_key")
        if key is not None and key in self.keys:
            return Reply("ok", self.keys[key])
        effect = {k: v for k, v in args.items() if k != "idempotency_key"}
        effect["tool"] = tool
        effect["created_at"] = self.clock.now()
        self.effects.append(effect)
        payload = {"n": len(self.effects)}
        if key is not None:
            self.keys[key] = payload
        if outcome == "crash":
            raise Crash
        if outcome == "lost_reply":
            return Reply("timeout")
        if outcome == "error":
            return Reply("error", detail="500")
        return Reply("ok", payload)

    def sends(self, tool: str) -> int:
        return sum(1 for name, _ in self.calls if name == tool)
