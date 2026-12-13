"""The agent loop, argument checks, the Ollama response parser and recordings."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from nottwice.agent.llm.base import AssistantTurn, Message, ToolCall
from nottwice.agent.llm.cassette import Cassette, RecordingModel
from nottwice.agent.llm.ollama import OllamaModel, parse_response
from nottwice.agent.loop import run_session
from nottwice.agent.schema import coerce_and_check
from nottwice.bench.runner import ModelSpec, RunSpec, execute_run
from nottwice.bench.task import load_tasks
from nottwice.sim import catalog

REFUND_SCHEMA = next(t for t in catalog.TOOLS if t["name"] == "refund")["parameters"]


def test_harmless_type_slips_are_fixed() -> None:
    args, problems = coerce_and_check(
        {"order_id": 1042, "amount": "$10.50", "extra": 1}, REFUND_SCHEMA
    )
    assert problems == []
    assert args == {"order_id": "1042", "amount": 10.5}


def test_real_mistakes_are_reported() -> None:
    _, problems = coerce_and_check({"amount": "ten"}, REFUND_SCHEMA)
    assert "amount must be a number" in problems
    assert "order_id is required" in problems


class Silent:
    name = "silent"

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Mapping[str, Any]]
    ) -> AssistantTurn:
        return AssistantTurn(content="I think I am done.")


class Sloppy:
    """Calls an unknown tool, then a bad refund, then finishes."""

    name = "sloppy"

    def __init__(self) -> None:
        self.turns = iter(
            [
                ToolCall("1", "teleport", {}),
                ToolCall("2", "refund", {"order_id": "1"}),
                ToolCall("3", "finish", {"status": "not_done", "summary": "gave up"}),
            ]
        )

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Mapping[str, Any]]
    ) -> AssistantTurn:
        return AssistantTurn(content="", tool_calls=(next(self.turns),))


def _session(model: Any) -> Any:
    return run_session(
        model=model,
        system_prompt="s",
        task_prompt="t",
        tools=catalog.model_tools(),
        execute=lambda tool, args, turn: {"status": "ok"},
        log=lambda kind, data: None,
        advance=lambda seconds: None,
    )


def test_a_model_that_stops_is_reminded_once() -> None:
    result = _session(Silent())
    assert (result.ended, result.model_calls, result.claim) == ("no_finish", 2, None)


def test_invalid_calls_are_counted_and_not_executed() -> None:
    result = _session(Sloppy())
    assert (result.invalid_calls, result.tool_calls, result.claim) == (2, 0, "not_done")


def test_ollama_responses_are_parsed() -> None:
    turn = parse_response(
        {
            "message": {
                "content": "",
                "tool_calls": [
                    {"function": {"name": "refund", "arguments": '{"order_id": "1", "amount": 5}'}}
                ],
            },
            "prompt_eval_count": 900,
            "eval_count": 40,
        }
    )
    assert turn.tool_calls[0].arguments == {"order_id": "1", "amount": 5}
    assert (turn.prompt_tokens, turn.output_tokens) == (900, 40)


def test_ollama_request_uses_native_tools_and_seed() -> None:
    body = OllamaModel("m", temperature=0.5, seed=7, num_ctx=4096).request_body(
        [], catalog.model_tools()
    )
    assert body["options"] == {"temperature": 0.5, "seed": 7, "num_ctx": 4096}
    assert body["tools"][0]["type"] == "function"


class Scripted:
    """A deterministic stand-in for a real model, so a recording can be made and replayed."""

    name = "fake-llm"

    def __init__(self) -> None:
        self.calls = 0

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Mapping[str, Any]]
    ) -> AssistantTurn:
        self.calls += 1
        if self.calls == 1:
            return AssistantTurn("", (ToolCall("a", "refund", {"order_id": "1042", "amount": 10}),))
        return AssistantTurn("", (ToolCall("b", "finish", {"status": "done", "summary": "ok"}),))


def test_a_recorded_run_replays_identically(tmp_path: Path) -> None:
    task = load_tasks()["refund-single"]
    spec = RunSpec(task.id, "F2", "S5", ModelSpec("ollama", "fake-llm"), 1, 0)
    cassette = Cassette(tmp_path / "c.jsonl.gz")
    recorder = RecordingModel(cassette, "record", inner=Scripted())
    first = execute_run(spec, task, lambda _s: recorder)
    cassette.save()
    replay = RecordingModel(Cassette(tmp_path / "c.jsonl.gz"), "replay", name="fake-llm")
    second = execute_run(spec, task, lambda _s: replay)
    assert first.row["outcome"] == second.row["outcome"] == "exactly_once"
    assert [e for e in first.events if e["kind"] != "run.graded"] == [
        e for e in second.events if e["kind"] != "run.graded"
    ]
