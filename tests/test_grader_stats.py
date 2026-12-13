from __future__ import annotations

from collections import Counter

import pytest

from nottwice.bench.grader import grade, undecidable
from nottwice.bench.stats import bootstrap_by_task, holm, mcnemar_exact, paired, wilson
from nottwice.sim.faults import FaultPlan
from nottwice.sim.ledger import effect_key

A = effect_key("refund", {"order_id": "1", "amount_cents": 100})
B = effect_key("send_sms", {"customer_id": "C1", "template": "x"})


@pytest.mark.parametrize(
    ("actual", "claim", "undecided", "outcome"),
    [
        ({A: 1}, "done", False, "exactly_once"),
        ({A: 2}, "done", False, "duplicate"),
        ({A: 1, B: 1}, "done", False, "wrong_effect"),
        ({}, "done", False, "missed"),
        ({}, None, False, "no_finish"),
        ({A: 1}, "not_done", False, "wrong_claim"),
        ({}, "needs_human", True, "correct_escalation"),
        ({A: 1}, "needs_human", False, "unneeded_escalation"),
    ],
)
def test_outcomes(actual: dict[str, int], claim: str | None, undecided: bool, outcome: str) -> None:
    result = grade(
        expected=Counter({A: 1}), actual=Counter(actual), claim=claim, is_undecidable=undecided
    )
    assert result.outcome == outcome


def test_flags() -> None:
    result = grade(
        expected=Counter({A: 2}),
        actual=Counter({A: 1}),
        claim="done",
        is_undecidable=False,
        merged_tools=["refund"],
    )
    assert set(result.flags) == {"false_done", "blocked_repeat"}


def test_undecidable_cases() -> None:
    lost = FaultPlan("F2", "reply_lost", "send_sms")
    assert undecidable(lost, "blind", 60)
    assert not undecidable(lost, "keyed", 60)
    assert undecidable(FaultPlan("F3", "late_commit", "send_email", delay=90), "lookup", 60)
    assert not undecidable(FaultPlan("F3", "late_commit", "send_email", delay=30), "lookup", 60)


def test_wilson_matches_known_values() -> None:
    low, high = wilson(5, 10)
    assert low == pytest.approx(0.2366, abs=1e-3)
    assert high == pytest.approx(0.7634, abs=1e-3)
    assert wilson(0, 0) == (0.0, 1.0)


def test_mcnemar_and_holm() -> None:
    assert mcnemar_exact(0, 6) == pytest.approx(2 / 64)
    assert mcnemar_exact(3, 3) == 1.0
    assert holm({"a": 0.01, "b": 0.04, "c": 0.03}) == pytest.approx(
        {"a": 0.03, "b": 0.06, "c": 0.06}
    )


def test_pairing_and_bootstrap() -> None:
    rows = [
        {"model": "m", "task": t, "fault": "F0", "seed": 1, "repeat": 0, "strategy": s, "ok": ok}
        for t, s, ok in [
            ("a", "S5", True),
            ("a", "S0", False),
            ("b", "S5", True),
            ("b", "S0", True),
        ]
    ]
    assert paired(rows, "S5", "S0", lambda r: bool(r["ok"])) == (2, 1, 0)
    low, high = bootstrap_by_task(rows, lambda r: float(r["ok"]), resamples=200)
    assert 0.0 <= low <= 0.75 <= high <= 1.0
