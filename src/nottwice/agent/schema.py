"""Check a model's tool arguments against the tool's schema, fixing harmless type slips.

Small models often send an ID as a number or an amount as a string. Those are converted.
Anything else wrong is reported back to the model as an error it can fix. Arguments the
schema does not know are dropped.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def coerce_and_check(
    arguments: Mapping[str, Any], schema: Mapping[str, Any]
) -> tuple[dict[str, Any], list[str]]:
    properties: Mapping[str, Any] = schema.get("properties", {})
    clean: dict[str, Any] = {}
    problems: list[str] = []
    for name, spec in properties.items():
        if name not in arguments or arguments[name] is None:
            continue
        value, problem = _coerce(name, arguments[name], spec)
        if problem:
            problems.append(problem)
        else:
            clean[name] = value
    for name in schema.get("required", []):
        if name not in clean and not any(p.startswith(f"{name} ") for p in problems):
            problems.append(f"{name} is required")
    return clean, problems


def _coerce(name: str, value: Any, spec: Mapping[str, Any]) -> tuple[Any, str | None]:
    kind = spec.get("type")
    if kind == "string":
        if _is_number(value):
            value = str(value)
        if not isinstance(value, str) or not value.strip():
            return value, f"{name} must be a non-empty string"
        if "enum" in spec and value.strip() not in spec["enum"]:
            return value, f"{name} must be one of: {', '.join(spec['enum'])}"
        return value.strip(), None
    if kind == "number":
        if isinstance(value, str):
            try:
                value = float(value.replace("$", "").replace(",", "").strip())
            except ValueError:
                return value, f"{name} must be a number"
        if not _is_number(value):
            return value, f"{name} must be a number"
        return value, None
    if kind == "array":
        if isinstance(value, str | int | float) and not isinstance(value, bool):
            value = [value]
        if not isinstance(value, list) or not value:
            return value, f"{name} must be a non-empty list"
        return [str(item) for item in value], None
    return value, None
