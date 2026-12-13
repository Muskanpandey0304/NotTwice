from __future__ import annotations

from typing import Any

import pytest

from nottwice.core import canonical_value, identity_of


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (10, "10"),
        (10.0, "10.00"),
        ("$10.00", 10),
        ("1,000.50", 1000.5),
        (" C17 ", "c17"),
        ("Main  Street", "main street"),
        (["2", "1"], ["1", "2"]),
        (1e2, 100),
    ],
)
def test_equal_values_have_the_same_canonical_form(a: Any, b: Any) -> None:
    assert canonical_value(a) == canonical_value(b)


@pytest.mark.parametrize(("a", "b"), [(10, 10.5), ("C17", "C18"), ("10", "10a")])
def test_different_values_stay_different(a: Any, b: Any) -> None:
    assert canonical_value(a) != canonical_value(b)


def test_identity_uses_only_the_declared_fields() -> None:
    first = identity_of("email", {"to": "C1", "template": "x", "body": "Hi"}, ["to", "template"])
    second = identity_of(
        "email", {"to": "c1", "template": "x", "body": "Hello"}, ["to", "template"]
    )
    assert first == second
