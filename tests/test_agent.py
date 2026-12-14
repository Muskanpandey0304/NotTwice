"""The agent loop, argument checks, the Ollama response parser and recordings."""

from __future__ import annotations

import io
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from email.message import Message as Headers
from pathlib import Path
from typing import Any

import pytest

from nottwice.agent.llm.base import AssistantTurn, Message, ToolCall
from nottwice.agent.llm.cassette import Cassette, RecordingModel
from nottwice.agent.llm.ollama import (
    ModelAborted,
    ModelTimeout,
    OllamaError,
    OllamaModel,
    parse_response,
)
from nottwice.agent.loop import run_session
from nottwice.agent.schema import coerce_and_check
from nottwice.bench import runner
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
    assert body["options"] == {"temperature": 0.5, "seed": 7, "num_ctx": 4096, "num_predict": 1024}
    assert body["tools"][0]["type"] == "function"


@pytest.mark.parametrize(
    ("text", "name", "arguments"),
    [
        (
            'finish(status="done", summary="Refunded.")',
            "finish",
            {"status": "done", "summary": "Refunded."},
        ),
        (
            '{"name": "refund", "parameters": {"order_id": "1042", "amount": 10}}',
            "refund",
            {"order_id": "1042", "amount": 10},
        ),
        (
            '```json\n{"name": "get_order", "arguments": {"order_id": "7"}}\n```',
            "get_order",
            {"order_id": "7"},
        ),
        (
            '<|python_tag|>send_sms(customer_id="C1", template="refund_sent")',
            "send_sms",
            {"customer_id": "C1", "template": "refund_sent"},
        ),
        (  # seen in the pilot: a sentence, then the call on its own last line
            'The ticket has been created.\n\nfinish(status="done", summary="Ticket created")',
            "finish",
            {"status": "done", "summary": "Ticket created"},
        ),
        (  # seen in the pilot: a stray dot before the call
            'You have just sent the SMS.\n\n.finish(status="done", summary="Sent")',
            "finish",
            {"status": "done", "summary": "Sent"},
        ),
    ],
)
def test_tool_calls_written_as_text_are_recovered(
    text: str, name: str, arguments: dict[str, Any]
) -> None:
    turn = parse_response({"message": {"content": text}})
    assert [(c.name, c.arguments) for c in turn.tool_calls] == [(name, arguments)]
    assert turn.extra["recovered_from_text"] is True


@pytest.mark.parametrize(
    "text",
    [
        "I refunded the order. Done!",
        'Sure: refund(order_id="1042", amount=10) is what I will do.',
        'I could call refund(order_id="1042", amount=10).\nBut I will not.',
        '{"order": {"refunded": "10.00"}}',
        "refund(1042, 10)",
        "",
    ],
)
def test_prose_is_not_mistaken_for_a_tool_call(text: str) -> None:
    turn = parse_response({"message": {"content": text}})
    assert turn.tool_calls == ()
    assert "recovered_from_text" not in turn.extra


def test_structured_calls_take_priority_over_text() -> None:
    turn = parse_response(
        {
            "message": {
                "content": 'finish(status="done", summary="x")',
                "tool_calls": [{"function": {"name": "get_order", "arguments": {"order_id": "1"}}}],
            }
        }
    )
    assert [c.name for c in turn.tool_calls] == ["get_order"]
    assert "recovered_from_text" not in turn.extra


class Recovering:
    """Writes its first tool call as text, then finishes with a structured call."""

    name = "recovering"

    def __init__(self) -> None:
        self.calls = 0

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Mapping[str, Any]]
    ) -> AssistantTurn:
        self.calls += 1
        if self.calls == 1:
            return parse_response({"message": {"content": 'get_order(order_id="1042")'}})
        return AssistantTurn("", (ToolCall("b", "finish", {"status": "done", "summary": "ok"}),))


def test_the_loop_counts_recovered_calls() -> None:
    result = _session(Recovering())
    assert (result.claim, result.tool_calls, result.text_calls) == ("done", 1, 1)


class Fails:
    name = "failing-model"

    def __init__(self, error: Exception) -> None:
        self.error = error

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Mapping[str, Any]]
    ) -> AssistantTurn:
        raise self.error


@pytest.mark.parametrize(
    "error",
    [
        ModelTimeout("no answer within 600 seconds"),
        ModelAborted("prediction aborted, token repeat limit reached"),
    ],
)
def test_a_failed_model_reply_is_recorded_and_the_grid_goes_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    monkeypatch.setattr(runner, "_model_factory", lambda *args: lambda _session: Fails(error))
    monkeypatch.setattr(OllamaModel, "describe", lambda self: {})
    tasks = load_tasks()
    specs = [
        RunSpec(task, "F0", "S0", ModelSpec("ollama", "failing-model"), 1, 0)
        for task in ("refund-single", "credit-single")
    ]
    rows = runner.run_grid(specs, tasks, tmp_path, progress=lambda _: None)
    assert [row["outcome"] for row in rows] == ["error", "error"]
    assert all(type(error).__name__ in row["error"] for row in rows)


def _http_500(body: str) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        "http://localhost:11434/api/chat",
        500,
        "Internal Server Error",
        Headers(),
        io.BytesIO(body.encode()),
    )


def test_ollama_aborting_a_repeating_reply_is_a_model_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def urlopen(*args: Any, **kwargs: Any) -> Any:
        raise _http_500('{"error":"prediction aborted, token repeat limit reached"}')

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    with pytest.raises(ModelAborted, match="token repeat limit"):
        OllamaModel("qwen2.5:7b").complete([{"role": "user", "content": "hi"}], [])


def test_other_ollama_http_errors_stop_the_grid_and_say_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def urlopen(*args: Any, **kwargs: Any) -> Any:
        raise _http_500('{"error":"model requires more system memory"}')

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    with pytest.raises(OllamaError, match="more system memory"):
        OllamaModel("qwen2.5:7b").complete([{"role": "user", "content": "hi"}], [])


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
