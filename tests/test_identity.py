from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from nottwice.core import Keyed, canonical_value, identity_of


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (10, "10"),
        (10.0, 10),
        (Decimal("10.00"), 10),
        (1e2, 100),
        (" C17 ", "C17"),
        ("Main  Street", "Main Street"),
        (["2", "1"], ["1", "2"]),
    ],
)
def test_equal_values_have_the_same_canonical_form(a: Any, b: Any) -> None:
    assert canonical_value(a) == canonical_value(b)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (10, 10.5),
        ("C17", "C18"),
        ("10", "10a"),
        ("1.10", "1.1"),  # two versions
        ("00123", "123"),  # two account numbers
        ("cus_AbC", "cus_aBc"),  # two customers
        ("/srv/Data", "/srv/data"),  # two folders
    ],
)
def test_different_values_stay_different(a: Any, b: Any) -> None:
    assert canonical_value(a) != canonical_value(b)


@pytest.mark.parametrize("written", [10, "10.00", "$10", " 10 "])
def test_a_field_can_be_compared_as_a_number(written: Any) -> None:
    assert canonical_value(written, as_number=True) == "10"


def test_a_field_can_ignore_capitals() -> None:
    assert canonical_value("Damaged", ignore_case=True) == canonical_value(
        "damaged", ignore_case=True
    )


def test_identity_uses_only_the_declared_fields() -> None:
    first = identity_of("email", {"to": "C1", "template": "x", "body": "Hi"}, ["to", "template"])
    second = identity_of(
        "email", {"to": " C1", "template": "x", "body": "Hello"}, ["to", "template"]
    )
    assert first == second


def test_loose_matching_is_only_for_identifying_fields() -> None:
    with pytest.raises(ValueError, match="amout"):
        Keyed(identify=("amount",), numbers=("amout",))
