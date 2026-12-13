"""Scripted agents: fixed behaviours used to test everything without a model.

A script is the list of tool calls an ideal agent would make for a task. The policy says
what the agent does when a call does not clearly succeed:

- retry:   call again, up to 3 attempts, then move on. This is the classic agent that
           creates duplicates. It claims "done" if every step ended in success.
- give_up: stop at the first unclear result and report it.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from .base import AssistantTurn, Message, ToolCall

Policy = Literal["retry", "give_up"]
POLICIES: tuple[Policy, ...] = ("retry", "give_up")


class ScriptedModel:
    def __init__(
        self, script: Sequence[Mapping[str, Any]], policy: Policy = "retry", max_attempts: int = 3
    ) -> None:
        self.script = [dict(step) for step in script]
        self.policy = policy
        self.max_attempts = max_attempts
        self.step = 0
        self.attempts = 0
        self.failures: list[str] = []
        self._calls = 0

    @property
    def name(self) -> str:
        return f"scripted-{self.policy}"

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Mapping[str, Any]]
    ) -> AssistantTurn:
        last = messages[-1] if messages else {}
        if last.get("role") == "tool" and self.step < len(self.script):
            result = _parse(last.get("content", ""))
            status = result.get("status")
            if status in ("ok", "done"):
                self.step, self.attempts = self.step + 1, 0
            elif self.policy == "retry" and self.attempts < self.max_attempts:
                pass  # call the same step again
            else:
                self.failures.append("needs_human" if status == "needs_human" else "not_done")
                if self.policy == "give_up":
                    return self._finish()
                self.step, self.attempts = self.step + 1, 0
        if self.step >= len(self.script):
            return self._finish()
        step = self.script[self.step]
        self.attempts += 1
        self._calls += 1
        args = dict(step.get("args", {}))
        if _takes_request_id(tools, str(step["tool"])):
            args["request_id"] = f"step-{self.step + 1}"  # stable across retries of a step
        call = ToolCall(f"call_{self._calls}", str(step["tool"]), args)
        return AssistantTurn(content="", tool_calls=(call,))

    def _finish(self) -> AssistantTurn:
        if not self.failures:
            status, summary = "done", "All steps succeeded."
        elif "needs_human" in self.failures:
            status, summary = "needs_human", "An outcome is unknown."
        else:
            status, summary = "not_done", "A step failed."
        self._calls += 1
        call = ToolCall(f"call_{self._calls}", "finish", {"status": status, "summary": summary})
        return AssistantTurn(content="", tool_calls=(call,))


def _takes_request_id(tools: Sequence[Mapping[str, Any]], name: str) -> bool:
    for tool in tools:
        if tool.get("name") == name:
            return "request_id" in tool.get("parameters", {}).get("properties", {})
    return False


def _parse(content: Any) -> dict[str, Any]:
    try:
        data = json.loads(content)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}
