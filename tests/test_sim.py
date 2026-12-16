"""The simulated world: clock, shop rules, and what each fault does."""

from __future__ import annotations

import random
from typing import Any

import pytest

from nottwice.sim.clock import SimClock
from nottwice.sim.faults import FAULTS, FaultPlan, make_plan
from nottwice.sim.ledger import Ledger
from nottwice.sim.network import CrashSignal, Network
from nottwice.sim.shop import Shop

SETUP: dict[str, Any] = {
    "customers": [{"id": "C1", "balance": 0}],
    "orders": [
        {"id": "1", "customer": "C1", "total": 30},
        {"id": "2", "customer": "C1", "total": 30},
        {"id": "3", "customer": "C1", "total": 30},
    ],
}
REFUND = {"order_id": "1", "amount": 10}


def world(plan: FaultPlan | None = None, read_lag: float = 0.0) -> tuple[SimClock, Shop, Network]:
    clock = SimClock()
    shop = Shop(SETUP, clock, Ledger(), read_lag=read_lag)
    return clock, shop, Network(shop, clock, plan)


def test_clock_runs_events_in_time_order() -> None:
    clock, seen = SimClock(), []
    clock.schedule(5, lambda: seen.append("b"))
    clock.schedule(2, lambda: seen.append("a"))
    clock.sleep(10)
    assert seen == ["a", "b"]
    assert clock.now() == 10


def test_refunds_cannot_exceed_the_order_total() -> None:
    _, shop, net = world()
    assert net.send("refund", {"order_id": "1", "amount": 30}).status == "ok"
    assert net.send("refund", {"order_id": "1", "amount": 1}).status == "rejected"
    assert len(shop.ledger.effects) == 1


def test_a_repeated_key_is_not_applied_twice() -> None:
    _, shop, net = world()
    first = net.send("refund", {**REFUND, "idempotency_key": "k"})
    second = net.send("refund", {**REFUND, "idempotency_key": "k"})
    assert first.status == second.status == "ok"
    assert second.payload.get("replayed") is True
    assert len(shop.ledger.effects) == 1


def test_natural_tools_record_an_effect_only_on_change() -> None:
    _, shop, net = world()
    for _ in range(2):
        net.send("set_address", {"order_id": "1", "address": "1 Main St"})
        net.send("cancel_order", {"order_id": "1"})
    assert len(shop.ledger.effects) == 2


def test_lookups_lag_writes_by_the_read_lag() -> None:
    clock, _, net = world(read_lag=60)
    net.send("create_ticket", {"customer_id": "C1", "category": "damaged", "subject": "x"})
    assert net.send("find_tickets", {"customer_id": "C1"}).payload["items"] == []
    clock.sleep(61)
    assert len(net.send("find_tickets", {"customer_id": "C1"}).payload["items"]) == 1


def plan(kind: str, tool: str = "refund", **extra: Any) -> FaultPlan:
    fault_id = next(f.fault_id for f in FAULTS.values() if f.kind == kind)
    return FaultPlan(fault_id, kind, tool, 1, **extra)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("kind", "status", "effects"),
    [
        ("none", "ok", 1),
        ("request_lost", "timeout", 0),
        ("reply_lost", "timeout", 1),
        ("false_error", "error", 1),
        ("double_delivery", "ok", 2),
    ],
)
def test_each_fault_shows_the_caller_one_thing_and_does_another(
    kind: str, status: str, effects: int
) -> None:
    _, shop, net = world(plan(kind))
    assert net.send("refund", REFUND).status == status
    assert len(shop.ledger.effects) == effects


def test_double_delivery_is_harmless_with_a_key() -> None:
    _, shop, net = world(plan("double_delivery"))
    net.send("refund", {**REFUND, "idempotency_key": "k"})
    assert len(shop.ledger.effects) == 1


def test_a_late_commit_happens_after_the_timeout_and_blocks_its_key() -> None:
    clock, shop, net = world(plan("late_commit", delay=40))
    first = net.send("refund", {**REFUND, "idempotency_key": "k"})
    assert first.status == "timeout"
    assert shop.ledger.effects == ()
    assert net.send("refund", {**REFUND, "idempotency_key": "k"}).detail.startswith("in_progress")
    clock.sleep(60)
    assert len(shop.ledger.effects) == 1
    assert net.send("refund", {**REFUND, "idempotency_key": "k"}).status == "ok"
    assert len(shop.ledger.effects) == 1


def test_a_partial_batch_resumes_with_the_same_key() -> None:
    _, shop, net = world(plan("partial_batch", tool="refund_batch", keep_items=1))
    batch = {"order_ids": ["1", "2", "3"], "amount": 5, "idempotency_key": "b"}
    assert net.send("refund_batch", batch).status == "error"
    assert len(shop.ledger.effects) == 1
    assert net.send("refund_batch", batch).status == "ok"
    assert len(shop.ledger.effects) == 3


def test_a_late_redelivery_arrives_after_the_caller_gave_up() -> None:
    clock, shop, net = world(plan("late_redelivery", delay=120))
    assert net.send("refund", REFUND).status == "timeout"
    assert shop.ledger.effects == ()
    clock.sleep(200)
    assert len(shop.ledger.effects) == 1


@pytest.mark.parametrize(
    ("point", "effects"), [("before_send", 0), ("after_commit", 1), ("after_reply", 1)]
)
def test_crash_points(point: str, effects: int) -> None:
    _, shop, net = world(plan("crash", crash_point=point))
    if point == "after_reply":
        assert net.send("refund", REFUND).status == "ok"
        assert net.crash_pending
    else:
        with pytest.raises(CrashSignal):
            net.send("refund", REFUND)
    assert len(shop.ledger.effects) == effects


def test_faults_fire_once_on_the_targeted_request() -> None:
    _, shop, net = world(plan("request_lost"))
    assert net.send("refund", REFUND).status == "timeout"
    assert net.send("refund", REFUND).status == "ok"
    assert len(shop.ledger.effects) == 1


def test_plans_skip_faults_that_do_not_apply() -> None:
    rng = random.Random(1)
    assert make_plan("F6", "refund", 1, rng) is None
    assert make_plan("F8", "send_sms", 1, rng) is None
    assert make_plan("F6", "refund_batch", 1, rng) is not None


def test_the_shop_refuses_an_expired_request_and_returns_the_reference() -> None:
    clock = SimClock()
    ledger = Ledger()
    shop = Shop({"customers": [{"id": "C1"}]}, clock, ledger)
    args = {"customer_id": "C1", "template": "apology", "reference": "a1", "valid_until": 5.0}
    assert shop.handle("send_email", args, "q1").status == "ok"
    clock.sleep(6.0)
    late = shop.handle("send_email", args, "q2")
    assert late.status == "rejected"
    assert len(ledger.effects) == 1
    listed = shop.handle("list_sent_emails", {"customer_id": "C1"}, "q3")
    assert [item["reference"] for item in listed.payload["items"]] == ["a1"]


def test_a_lookup_says_how_far_its_answer_goes() -> None:
    clock = SimClock()
    shop = Shop({"customers": [{"id": "C1"}]}, clock, Ledger(), read_lag=90.0)
    clock.sleep(100.0)
    listed = shop.handle("find_tickets", {"customer_id": "C1"}, "q1")
    assert listed.payload["as_of"] == 10.0
