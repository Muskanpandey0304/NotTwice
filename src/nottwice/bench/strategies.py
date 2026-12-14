"""The strategies under test, and the executors that carry out a model's tool calls.

S0 plain agent         no protection
S1 prompt only         the system prompt asks for exactly-once behaviour
S2 blind retries       the harness retries timeouts and errors with fresh requests
S3 keys only           the harness sends one key per tool call and reuses it on its retries
S4 guard, content      full guard; identity from content only (blocks intended repeats)
S5 guard, full         full guard with the uncertainty-scoped occurrence rule
S6 guard, model keys   full guard; identity from a request_id the model chooses
S7 guard, proof only   S5, but a lookup that finds nothing asks a person, never resends
S8 guard, checked      S7, and the final status is checked against the journal
S9 guard, expiry       S8, and tickets and emails carry a reference and an expiry, which
                       makes an empty lookup proof that it is safe to resend
S10 guard, freshness   S9, and an empty lookup counts only if it says it is recent enough
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any, Literal

from nottwice.agent import prompts
from nottwice.core import Blind, Contract, Guard, IdentityMode, Journal, Keyed, Lookup, Natural
from nottwice.core import Reply as GuardReply
from nottwice.sim import catalog
from nottwice.sim.clock import SimClock
from nottwice.sim.network import NetReply, Network

SETTLE_SECONDS = 60.0
HARNESS_RETRIES = 3

_SHOP_CONTRACTS: dict[str, Contract] = {
    "refund": Keyed(identify=("order_id", "amount")),
    "refund_batch": Keyed(identify=("order_ids", "amount")),
    "add_credit": Keyed(identify=("customer_id", "amount")),
    "create_ticket": Lookup(
        identify=("customer_id", "category"),
        lookup_tool="find_tickets",
        lookup_args=("customer_id",),
        settle_seconds=SETTLE_SECONDS,
        on_not_found="resend",
    ),
    "send_email": Lookup(
        identify=("customer_id", "template"),
        lookup_tool="list_sent_emails",
        lookup_args=("customer_id",),
        settle_seconds=SETTLE_SECONDS,
        on_not_found="resend",
    ),
    "send_sms": Blind(identify=("customer_id", "template")),
    "set_address": Natural(identify=("order_id", "address")),
    "cancel_order": Natural(identify=("order_id",)),
}

# In the shop neither capitals nor the way a number is written change which thing is meant,
# and the recorded experiments were run on that basis.
LAB_CONTRACTS: dict[str, Contract] = {
    tool: replace(contract, numbers=contract.identify, ignore_case=contract.identify)
    for tool, contract in _SHOP_CONTRACTS.items()
}

# S7: the same tools, but nothing is resent on the strength of a lookup alone.
PROOF_ONLY_CONTRACTS: dict[str, Contract] = {
    tool: replace(contract, on_not_found="ask") if isinstance(contract, Lookup) else contract
    for tool, contract in LAB_CONTRACTS.items()
}

# S9: a service that stores the guard's reference and refuses requests after a deadline.
EXPIRY_SECONDS = 30.0
EXPIRY_CONTRACTS: dict[str, Contract] = {
    tool: replace(
        contract, ref_param="reference", expiry_param="valid_until", expires_after=EXPIRY_SECONDS
    )
    if isinstance(contract, Lookup)
    else contract
    for tool, contract in PROOF_ONLY_CONTRACTS.items()
}

# S10: the lookups also say up to what time they are complete.
FRESH_CONTRACTS: dict[str, Contract] = {
    tool: replace(contract, as_of_field="as_of") if isinstance(contract, Lookup) else contract
    for tool, contract in EXPIRY_CONTRACTS.items()
}

Kind = Literal["plain", "retry", "keys", "guard"]
Execute = Callable[[str, dict[str, Any], int], dict[str, Any]]
EventSink = Callable[[str, dict[str, Any]], None]


@dataclass(frozen=True)
class Strategy:
    id: str
    name: str
    kind: Kind
    prompt_extras: tuple[str, ...] = ()
    identity: IdentityMode | None = None
    request_id_param: bool = False
    proof_only: bool = False
    checks_report: bool = False
    expiry: bool = False
    checks_freshness: bool = False


STRATEGIES: dict[str, Strategy] = {
    s.id: s
    for s in (
        Strategy("S0", "plain agent", "plain"),
        Strategy("S1", "prompt only", "plain", (prompts.EXACTLY_ONCE_RULE,)),
        Strategy("S2", "blind retries", "retry"),
        Strategy("S3", "keys only", "keys"),
        Strategy("S4", "guard, content identity", "guard", (prompts.RECEIPT_RULE,), "content"),
        Strategy("S5", "guard, full", "guard", (prompts.RECEIPT_RULE,), "scoped"),
        Strategy(
            "S6",
            "guard, model-made keys",
            "guard",
            (prompts.RECEIPT_RULE, prompts.REQUEST_ID_RULE),
            "model_key",
            request_id_param=True,
        ),
        Strategy(
            "S7",
            "guard, proof-only resend",
            "guard",
            (prompts.RECEIPT_RULE,),
            "scoped",
            proof_only=True,
        ),
        Strategy(
            "S8",
            "guard, checked report",
            "guard",
            (prompts.RECEIPT_RULE,),
            "scoped",
            proof_only=True,
            checks_report=True,
        ),
        Strategy(
            "S9",
            "guard, expiry and reference",
            "guard",
            (prompts.RECEIPT_RULE,),
            "scoped",
            proof_only=True,
            checks_report=True,
            expiry=True,
        ),
        Strategy(
            "S10",
            "guard, checked freshness",
            "guard",
            (prompts.RECEIPT_RULE,),
            "scoped",
            proof_only=True,
            checks_report=True,
            expiry=True,
            checks_freshness=True,
        ),
    )
}


def _contracts_for(strategy: Strategy) -> dict[str, Contract]:
    if strategy.checks_freshness:
        return FRESH_CONTRACTS
    if strategy.expiry:
        return EXPIRY_CONTRACTS
    return PROOF_ONLY_CONTRACTS if strategy.proof_only else LAB_CONTRACTS


def format_reply(reply: NetReply) -> dict[str, Any]:
    """What a model sees from a plain API call."""
    if reply.status == "ok":
        # "as_of" is for the guard: a model sees the same replies under every strategy.
        payload = {k: v for k, v in reply.payload.items() if k != "as_of"}
        return {"status": "ok", **payload}
    if reply.status == "rejected":
        return {"status": "error", "error": "rejected", "message": reply.detail}
    if reply.status == "timeout":
        return {"status": "error", "error": "timeout", "message": "No reply within 10 seconds."}
    return {"status": "error", "error": "server_error", "message": reply.detail or "Server error."}


class NetworkTransport:
    """Lets the guard (which knows nothing of the lab) send over the simulated network."""

    def __init__(self, network: Network) -> None:
        self.network = network

    def send(self, tool: str, args: Mapping[str, Any]) -> GuardReply:
        reply = self.network.send(tool, args)
        return GuardReply(reply.status, dict(reply.payload), reply.detail)


class Harness:
    """Executes tool calls for one agent session under one strategy."""

    def __init__(
        self,
        strategy: Strategy,
        network: Network,
        clock: SimClock,
        *,
        journal: Journal,
        scope: str,
        session: str,
        log: EventSink,
    ) -> None:
        self.strategy = strategy
        self.network = network
        self.clock = clock
        self.scope = scope
        self.session = session
        self.log = log
        self._keys_minted = 0
        self.guard: Guard | None = None
        if strategy.kind == "guard":
            self.guard = Guard(
                journal=journal,
                transport=NetworkTransport(network),
                contracts=_contracts_for(strategy),
                clock=clock,
                scope=scope,
                session=session,
                identity_mode=strategy.identity or "scoped",
                on_event=log,
            )

    def execute(self, tool: str, args: dict[str, Any], turn: int) -> dict[str, Any]:
        kind = self.strategy.kind
        if self.guard is not None and self.guard.guards(tool):
            return self.guard.call(tool, args, turn).to_dict()
        args = {k: v for k, v in args.items() if k != "request_id"}
        if tool in catalog.READ_TOOLS or kind == "plain":
            return format_reply(self.network.send(tool, args))
        if kind == "keys" and tool in catalog.KEYED_TOOLS:
            self._keys_minted += 1
            args = {**args, "idempotency_key": f"{self.scope}-{self.session}-{self._keys_minted}"}
        elif kind == "keys":
            return format_reply(self.network.send(tool, args))
        return format_reply(self._with_retries(tool, args))

    def _with_retries(self, tool: str, args: dict[str, Any]) -> NetReply:
        reply = self.network.send(tool, args)
        for attempt in range(HARNESS_RETRIES):
            if reply.status in ("ok", "rejected"):
                break
            self.clock.sleep(2.0**attempt)
            self.log("harness.retry", {"tool": tool, "attempt": attempt + 2})
            reply = self.network.send(tool, args)
        return reply
