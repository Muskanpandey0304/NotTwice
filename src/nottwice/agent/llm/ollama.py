"""Local models through Ollama's native chat API (standard library HTTP, no extra package).

Ollama silently cuts prompts longer than its context window (`num_ctx`). The backend
estimates the prompt size before sending and refuses prompts that may not fit, so a run
fails loudly instead of quietly losing its instructions.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from typing import Any

from .base import AssistantTurn, Message, ToolCall

CHARS_PER_TOKEN = 3.0  # deliberately low, so the size estimate errs on the safe side


class ContextTooLong(Exception):
    pass


class OllamaError(Exception):
    pass


class OllamaModel:
    def __init__(
        self,
        model: str,
        *,
        base_url: str = "http://localhost:11434",
        temperature: float = 0.0,
        seed: int = 0,
        num_ctx: int = 8192,
        timeout: float = 900.0,
        keep_alive: str = "30m",
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.temperature = temperature
        self.seed = seed
        self.num_ctx = num_ctx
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
        except urllib.error.URLError as error:
            raise OllamaError(f"cannot reach Ollama at {self.base_url}: {error}") from error
        if not isinstance(data, dict) or "error" in data:
            raise OllamaError(f"Ollama error: {data}")
        return data

    def _get(self, path: str) -> dict[str, Any]:
        try:
            with urllib.request.urlopen(self.base_url + path, timeout=30) as response:
                data = json.loads(response.read())
        except urllib.error.URLError as error:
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


def parse_response(data: Mapping[str, Any]) -> AssistantTurn:
    message = data.get("message") or {}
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
    return AssistantTurn(
        content=str(message.get("content") or ""),
        tool_calls=tuple(calls),
        prompt_tokens=data.get("prompt_eval_count"),
        output_tokens=data.get("eval_count"),
        extra={"total_duration_ns": data.get("total_duration")},
    )
