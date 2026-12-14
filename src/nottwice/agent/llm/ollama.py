"""Local models through Ollama's native chat API (standard library HTTP, no extra package).

Three protections, all found necessary in the pilot or in Ollama's documented behaviour:

- Ollama silently cuts prompts longer than its context window (`num_ctx`). The backend
  estimates the prompt size before sending and refuses prompts that may not fit, so a run
  fails loudly instead of quietly losing its instructions.
- Each reply is capped at `max_output_tokens`, so a model that starts repeating itself
  cannot run for half an hour. Ollama may also abort such a reply itself ("token repeat
  limit reached", HTTP 500). That is the model failing on this run, not Ollama being
  down, so it is raised as `ModelAborted` and the run is recorded as an error.
- Some models (Llama 3.1 in particular) sometimes write a tool call as plain text instead
  of a structured call. If a reply has no structured call and its whole text is exactly one
  call, in JSON form or call form, it is read as that call and marked as recovered
  (docs/adr/0005). The same rule applies under every strategy.
"""

from __future__ import annotations

import ast
import json
import re
import socket
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from typing import Any

from .base import AssistantTurn, Message, ToolCall

CHARS_PER_TOKEN = 3.0  # deliberately low, so the size estimate errs on the safe side


class ContextTooLong(Exception):
    pass


class ModelTimeout(Exception):
    """One request took longer than the timeout. The run is recorded as an error."""


class ModelAborted(Exception):
    """Ollama stopped the reply because the model kept repeating itself. The run is
    recorded as an error."""


class OllamaError(Exception):
    """Ollama cannot be reached or refused the request. The grid stops."""


ABORT_MARKERS = ("token repeat limit",)


class OllamaModel:
    def __init__(
        self,
        model: str,
        *,
        base_url: str = "http://localhost:11434",
        temperature: float = 0.0,
        seed: int = 0,
        num_ctx: int = 8192,
        max_output_tokens: int = 1024,
        timeout: float = 600.0,
        keep_alive: str = "30m",
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.temperature = temperature
        self.seed = seed
        self.num_ctx = num_ctx
        self.max_output_tokens = max_output_tokens
        self.timeout = timeout
        self.keep_alive = keep_alive

    @property
    def name(self) -> str:
        return self.model

    def request_body(
        self, messages: Sequence[Message], tools: Sequence[Mapping[str, Any]]
    ) -> dict[str, Any]:
        return {
            "model": self.model,
            "messages": [dict(m) for m in messages],
            "tools": [{"type": "function", "function": dict(t)} for t in tools],
            "stream": False,
            "keep_alive": self.keep_alive,
            "options": {
                "temperature": self.temperature,
                "seed": self.seed,
                "num_ctx": self.num_ctx,
                "num_predict": self.max_output_tokens,
            },
        }

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Mapping[str, Any]]
    ) -> AssistantTurn:
        body = self.request_body(messages, tools)
        estimate = len(json.dumps(body)) / CHARS_PER_TOKEN
        if estimate > 0.9 * self.num_ctx:
            raise ContextTooLong(
                f"prompt may be about {estimate:.0f} tokens; num_ctx is {self.num_ctx}"
            )
        data = self._post("/api/chat", body)
        return parse_response(data)

    def _post(self, path: str, body: Mapping[str, Any]) -> dict[str, Any]:
        request = urllib.request.Request(
            self.base_url + path,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = json.loads(response.read())
        except TimeoutError as error:
            raise ModelTimeout(f"no answer within {self.timeout:.0f} seconds") from error
        except urllib.error.HTTPError as error:
            detail = _error_detail(error)
            if any(marker in detail for marker in ABORT_MARKERS):
                raise ModelAborted(detail) from error
            raise OllamaError(f"Ollama error (HTTP {error.code}): {detail}") from error
        except urllib.error.URLError as error:
            if isinstance(error.reason, TimeoutError | socket.timeout):
                raise ModelTimeout(f"no answer within {self.timeout:.0f} seconds") from error
            raise OllamaError(f"cannot reach Ollama at {self.base_url}: {error}") from error
        if not isinstance(data, dict) or "error" in data:
            raise OllamaError(f"Ollama error: {data}")
        return data

    def _get(self, path: str) -> dict[str, Any]:
        try:
            with urllib.request.urlopen(self.base_url + path, timeout=30) as response:
                data = json.loads(response.read())
        except (urllib.error.URLError, TimeoutError) as error:
            raise OllamaError(f"cannot reach Ollama at {self.base_url}: {error}") from error
        return data if isinstance(data, dict) else {}

    def describe(self) -> dict[str, Any]:
        """Ollama version and the model's digest, stored with each run."""
        version = self._get("/api/version").get("version", "unknown")
        digest = "unknown"
        for entry in self._get("/api/tags").get("models", []):
            if entry.get("name") == self.model or entry.get("model") == self.model:
                digest = entry.get("digest", "unknown")
        return {"ollama_version": version, "model_digest": digest}


def _error_detail(error: urllib.error.HTTPError) -> str:
    """The `error` field of Ollama's JSON error body, or the raw body."""
    try:
        body = error.read().decode(errors="replace")
    except OSError:
        return str(error)
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return body.strip() or str(error)
    detail = data.get("error") if isinstance(data, dict) else None
    return detail if isinstance(detail, str) else body.strip()


def parse_response(data: Mapping[str, Any]) -> AssistantTurn:
    message = data.get("message") or {}
    content = str(message.get("content") or "")
    calls = []
    for index, raw in enumerate(message.get("tool_calls") or []):
        function = raw.get("function") or {}
        arguments = function.get("arguments", {})
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError:
                arguments = {"_unparsed": arguments}
        if not isinstance(arguments, dict):
            arguments = {"_unparsed": arguments}
        call_id = str(raw.get("id") or f"call_{index}")
        calls.append(ToolCall(call_id, str(function.get("name", "")), arguments))
    extra: dict[str, Any] = {
        "total_duration_ns": data.get("total_duration"),
        "done_reason": data.get("done_reason"),
    }
    if not calls:
        recovered = call_from_text(content)
        if recovered is not None:
            calls.append(recovered)
            extra["recovered_from_text"] = True
    return AssistantTurn(
        content=content,
        tool_calls=tuple(calls),
        prompt_tokens=data.get("prompt_eval_count"),
        output_tokens=data.get("eval_count"),
        extra=extra,
    )


_FENCE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")
_CALL = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\s*\(.*\)$", re.DOTALL)


def call_from_text(content: str) -> ToolCall | None:
    """Read a tool call that a model wrote as text, in JSON form or call form.

    Accepted forms:  {"name": "refund", "parameters": {...}}   (or "arguments")
                     refund(order_id="1042", amount=10)
    The call must be the whole reply, or the whole last line after some prose, as in
    "The ticket has been created.\\n\\nfinish(status=\\"done\\", ...)". A call in the middle
    of a sentence is left alone.
    """
    text = content.strip().removeprefix("<|python_tag|>").strip()
    text = _FENCE.sub("", text).strip()
    if not text:
        return None
    call = _parse_call(text)
    if call is None and "\n" in text:
        last_line = text.splitlines()[-1].strip().lstrip(".`>*- ").strip()
        call = _parse_call(last_line)
    return call


def _parse_call(text: str) -> ToolCall | None:
    if text.startswith("{") and text.endswith("}"):
        try:
            data = json.loads(text)
        except ValueError:
            return None
        if not isinstance(data, dict) or not isinstance(data.get("name"), str):
            return None
        arguments = data.get("parameters", data.get("arguments", {}))
        if not isinstance(arguments, dict):
            return None
        return ToolCall("text_0", data["name"], arguments)
    if _CALL.match(text):
        try:
            node = ast.parse(text, mode="eval").body
        except SyntaxError:
            return None
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or node.args:
            return None
        arguments = {}
        for keyword in node.keywords:
            if keyword.arg is None:
                return None
            try:
                arguments[keyword.arg] = ast.literal_eval(keyword.value)
            except ValueError:
                return None
        return ToolCall("text_0", node.func.id, arguments)
    return None
