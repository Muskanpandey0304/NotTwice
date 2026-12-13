"""The ledger: an append-only record of every real effect in the shop.

Only the grader reads it. The guard never sees it, and neither does the agent.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass


def effect_key(tool: str, fields: Mapping[str, object]) -> str:
    """A stable text key for one kind of effect, such as a refund of 10.00 on order 1042."""
    return json.dumps({"tool": tool, **{k: str(v) for k, v in fields.items()}}, sort_keys=True)


@dataclass(frozen=True)
class Effect:
    at: float
    tool: str
    fields: tuple[tuple[str, str], ...]
    request_id: str

    @property
    def key(self) -> str:
        return effect_key(self.tool, dict(self.fields))


class Ledger:
    def __init__(self, on_record: Callable[[Effect], None] | None = None) -> None:
        self._effects: list[Effect] = []
        self._on_record = on_record

    def record(self, at: float, tool: str, fields: Mapping[str, object], request_id: str) -> Effect:
        effect = Effect(at, tool, tuple(sorted((k, str(v)) for k, v in fields.items())), request_id)
        self._effects.append(effect)
        if self._on_record is not None:
            self._on_record(effect)
        return effect

    @property
    def effects(self) -> tuple[Effect, ...]:
        return tuple(self._effects)

    def counts(self) -> Counter[str]:
        return Counter(effect.key for effect in self._effects)
