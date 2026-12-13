"""Record every model response, and replay a run exactly without calling the model.

Because the lab is deterministic for a given seed, replaying the recorded responses
reproduces the whole run: same tool calls, same faults, same grade. CI and the public
demo use replays, so they need no model and no GPU.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from .base import AssistantTurn, ChatModel, Message


class MissingRecording(Exception):
    pass


def request_key(model: str, messages: Sequence[Message], tools: Sequence[Mapping[str, Any]]) -> str:
    raw = json.dumps([model, list(messages), list(tools)], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


class Cassette:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.entries: list[dict[str, Any]] = []
        if path.exists():
            with gzip.open(path, "rt", encoding="utf-8") as handle:
                self.entries = [json.loads(line) for line in handle if line.strip()]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(self.path, "wt", encoding="utf-8") as handle:
            for entry in self.entries:
                handle.write(json.dumps(entry, sort_keys=True) + "\n")


class RecordingModel:
    """Wraps a model. In record mode it calls the model and stores each turn; in replay
    mode it returns the stored turns, matched by the exact request."""

    def __init__(
        self,
        cassette: Cassette,
        mode: Literal["record", "replay"],
        inner: ChatModel | None = None,
        name: str | None = None,
    ) -> None:
        if mode == "record" and inner is None:
            raise ValueError("record mode needs a model to call")
        self.cassette = cassette
        self.mode = mode
        self.inner = inner
        self._name = name or (inner.name if inner is not None else "replay")
        self._replay: dict[str, list[dict[str, Any]]] = {}
        for entry in cassette.entries:
            self._replay.setdefault(entry["key"], []).append(entry["turn"])

    @property
    def name(self) -> str:
        return self._name

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Mapping[str, Any]]
    ) -> AssistantTurn:
        key = request_key(self._name, messages, tools)
        if self.mode == "replay":
            queue = self._replay.get(key)
            if not queue:
                raise MissingRecording(f"no recorded response for request {key[:12]}")
            return AssistantTurn.from_dict(queue.pop(0))
        assert self.inner is not None
        turn = self.inner.complete(messages, tools)
        self.cassette.entries.append({"key": key, "turn": turn.to_dict()})
        return turn
