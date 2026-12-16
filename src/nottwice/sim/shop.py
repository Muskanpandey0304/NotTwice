"""The fake shop: orders, customers, refunds, credits, tickets, emails and SMS.

The shop behaves like a reasonable real server:

- Keyed tools (catalog.KEYED_TOOLS) accept an `idempotency_key`. A repeated key returns the
  stored result instead of acting again; a key whose request is still being processed
  returns `in_progress`.
- A write can be told to commit later (a late commit); it then runs from the clock's queue.
- Read tools can lag behind writes by `read_lag` seconds (stale lookups).
- create_ticket and send_email accept a `reference`, which is stored and returned by
  lookups, and a `valid_until` time, after which the request is refused.
- find_tickets and list_sent_emails say in `as_of` up to what time their answer is complete.

Every real effect is written to the ledger. Natural tools (set_address, cancel_order)
record an effect only when they actually change something.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from . import catalog
from .clock import SimClock
from .ledger import Ledger

Status = Literal["ok", "rejected", "error", "in_progress", "accepted"]


class Rejected(Exception):
    """The request is invalid; nothing happened."""


class PartialFailure(Exception):
    """A batch stopped part-way; some items took effect."""


@dataclass(frozen=True)
class ShopResponse:
    status: Status
    payload: dict[str, Any] = field(default_factory=dict)
    detail: str = ""


def to_cents(value: object) -> int:
    text = str(value).strip().replace("$", "").replace(",", "")
    try:
        amount = Decimal(text)
    except InvalidOperation as error:
        raise Rejected(f"not an amount: {value!r}") from error
    if not amount.is_finite():
        raise Rejected(f"not an amount: {value!r}")
    return int((amount * 100).quantize(Decimal(1)))


def money(cents: int) -> str:
    return f"{cents / 100:.2f}"


def normalise_text(value: object) -> str:
    return " ".join(str(value).split()).casefold()


def ledger_fields(tool: str, args: Mapping[str, Any]) -> dict[str, object]:
    """The fields the ledger records for one effect of `tool`, from tool-style arguments.

    The grader uses this to turn a task's expected effects into ledger keys.
    """
    if tool in ("refund", "add_credit"):
        owner = "order_id" if tool == "refund" else "customer_id"
        return {owner: str(args[owner]).strip(), "amount_cents": to_cents(args["amount"])}
    if tool == "create_ticket":
        return {"customer_id": str(args["customer_id"]).strip(), "category": args["category"]}
    if tool in ("send_email", "send_sms"):
        return {"customer_id": str(args["customer_id"]).strip(), "template": args["template"]}
    if tool == "set_address":
        return {
            "order_id": str(args["order_id"]).strip(),
            "address": normalise_text(args["address"]),
        }
    if tool == "cancel_order":
        return {"order_id": str(args["order_id"]).strip()}
    raise ValueError(f"no ledger effect for tool {tool!r}")


@dataclass
class Order:
    id: str
    customer: str
    total_cents: int
    refunded_cents: int = 0
    status: str = "open"
    address: str = ""

    def view(self) -> dict[str, Any]:
        return {
            "order_id": self.id,
            "customer_id": self.customer,
            "total": money(self.total_cents),
            "refunded": money(self.refunded_cents),
            "status": self.status,
            "address": self.address,
        }


@dataclass
class Customer:
    id: str
    balance_cents: int = 0


@dataclass
class KeyEntry:
    state: Literal["pending", "committed", "rejected", "partial"]
    payload: dict[str, Any] = field(default_factory=dict)
    reason: str = ""
    done_items: set[str] = field(default_factory=set)


class Shop:
    def __init__(
        self,
        setup: Mapping[str, Any],
        clock: SimClock,
        ledger: Ledger,
        keyed_tools: frozenset[str] = catalog.KEYED_TOOLS,
        read_lag: float = 0.0,
    ) -> None:
        self.clock = clock
        self.ledger = ledger
        self.keyed_tools = keyed_tools
        self.read_lag = read_lag
        self.orders: dict[str, Order] = {}
        self.customers: dict[str, Customer] = {}
        self.records: dict[str, list[dict[str, Any]]] = {"ticket": [], "email": [], "sms": []}
        self._keys: dict[str, KeyEntry] = {}
        self._counter = 0
        for row in setup.get("customers", []):
            self.customers[str(row["id"])] = Customer(
                str(row["id"]), to_cents(row.get("balance", 0))
            )
        for row in setup.get("orders", []):
            order = Order(
                id=str(row["id"]),
                customer=str(row["customer"]),
                total_cents=to_cents(row["total"]),
                refunded_cents=to_cents(row.get("refunded", 0)),
                status=str(row.get("status", "open")),
                address=str(row.get("address", "")),
            )
            self.orders[order.id] = order
            self.customers.setdefault(order.customer, Customer(order.customer))
        for row in setup.get("tickets", []):
            self.records["ticket"].append({**row, "created_at": float(row.get("created_at", -1))})
        for row in setup.get("emails", []):
            self.records["email"].append({**row, "created_at": float(row.get("created_at", -1))})

    # ---- entry point -------------------------------------------------------------------

    def handle(
        self,
        tool: str,
        args: Mapping[str, Any],
        request_id: str,
        commit_delay: float = 0.0,
        fail_after: int | None = None,
    ) -> ShopResponse:
        """Process one delivered request. Read tools always answer at once."""
        if tool in catalog.READ_TOOLS:
            try:
                return ShopResponse("ok", self._read(tool, args))
            except Rejected as error:
                return ShopResponse("rejected", detail=str(error))
        if tool not in catalog.WRITE_TOOLS:
            return ShopResponse("rejected", detail=f"unknown tool {tool}")

        key = self._key_of(tool, args)
        entry = self._keys.get(key) if key else None
        if entry is not None:
            if entry.state == "committed":
                return ShopResponse("ok", {**entry.payload, "replayed": True})
            if entry.state == "rejected":
                return ShopResponse("rejected", detail=entry.reason)
            if entry.state == "pending":
                return ShopResponse("in_progress", detail="a request with this key is in progress")
        if key and entry is None:
            entry = KeyEntry("pending")
            self._keys[key] = entry

        if commit_delay > 0:
            if entry is not None:
                entry.state = "pending"
            pending_entry = entry

            def commit_later() -> None:
                self._commit(tool, args, request_id, pending_entry, None)

            self.clock.schedule(self.clock.now() + commit_delay, commit_later)
            return ShopResponse("accepted")
        return self._commit(tool, args, request_id, entry, fail_after)

    def _key_of(self, tool: str, args: Mapping[str, Any]) -> str | None:
        if tool not in self.keyed_tools:
            return None
        key = args.get("idempotency_key")
        return f"{tool}:{key}" if key else None

    def _commit(
        self,
        tool: str,
        args: Mapping[str, Any],
        request_id: str,
        entry: KeyEntry | None,
        fail_after: int | None,
    ) -> ShopResponse:
        try:
            payload = self._write(tool, args, request_id, entry, fail_after)
        except Rejected as error:
            if entry is not None:
                entry.state, entry.reason = "rejected", str(error)
            return ShopResponse("rejected", detail=str(error))
        except PartialFailure as error:
            if entry is not None:
                entry.state = "partial"
            return ShopResponse("error", detail=str(error))
        if entry is not None:
            entry.state, entry.payload = "committed", payload
        return ShopResponse("ok", payload)

    # ---- reads ---------------------------------------------------------------------------

    def _visible(self, kind: str, customer_id: str) -> list[dict[str, Any]]:
        cutoff = self.clock.now() - self.read_lag
        return [
            dict(row)
            for row in self.records[kind]
            if row["customer_id"] == customer_id and row["created_at"] <= cutoff
        ]

    def _read(self, tool: str, args: Mapping[str, Any]) -> dict[str, Any]:
        if tool == "get_order":
            return {"order": self._order(args).view()}
        customer_id = self._customer(args).id
        if tool == "get_customer":
            balance = self.customers[customer_id].balance_cents
            return {"customer": {"customer_id": customer_id, "balance": money(balance)}}
        kind = "ticket" if tool == "find_tickets" else "email"
        as_of = self.clock.now() - self.read_lag
        return {"items": self._visible(kind, customer_id), "as_of": as_of}

    # ---- writes --------------------------------------------------------------------------

    def _next_id(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}{self._counter}"

    def _order(self, args: Mapping[str, Any]) -> Order:
        order = self.orders.get(str(args.get("order_id", "")).strip())
        if order is None:
            raise Rejected(f"unknown order {args.get('order_id')!r}")
        return order

    def _customer(self, args: Mapping[str, Any]) -> Customer:
        customer = self.customers.get(str(args.get("customer_id", "")).strip())
        if customer is None:
            raise Rejected(f"unknown customer {args.get('customer_id')!r}")
        return customer

    @staticmethod
    def _choice(args: Mapping[str, Any], name: str, allowed: Sequence[str]) -> str:
        value = str(args.get(name, "")).strip()
        if value not in allowed:
            raise Rejected(f"{name} must be one of {', '.join(allowed)}")
        return value

    def _refuse_expired(self, args: Mapping[str, Any]) -> None:
        deadline = args.get("valid_until")
        if deadline is not None and self.clock.now() > float(deadline):
            raise Rejected("the request expired before it arrived")

    @staticmethod
    def _reference(args: Mapping[str, Any]) -> dict[str, str]:
        reference = args.get("reference")
        return {"reference": str(reference)} if reference else {}

    def _refund_one(self, order: Order, cents: int, request_id: str) -> None:
        if cents <= 0:
            raise Rejected("amount must be positive")
        if order.refunded_cents + cents > order.total_cents:
            raise Rejected(
                f"refund of {money(cents)} would exceed order {order.id}'s total "
                f"({money(order.refunded_cents)} of {money(order.total_cents)} already refunded)"
            )
        order.refunded_cents += cents
        self.ledger.record(
            self.clock.now(), "refund", {"order_id": order.id, "amount_cents": cents}, request_id
        )

    def _write(
        self,
        tool: str,
        args: Mapping[str, Any],
        request_id: str,
        entry: KeyEntry | None,
        fail_after: int | None,
    ) -> dict[str, Any]:
        now = self.clock.now()
        if tool == "refund":
            order, cents = self._order(args), to_cents(args.get("amount"))
            self._refund_one(order, cents, request_id)
            return {"refund_id": self._next_id("R"), "order": order.view()}

        if tool == "refund_batch":
            ids = args.get("order_ids")
            if not isinstance(ids, list) or not ids:
                raise Rejected("order_ids must be a non-empty list")
            cents = to_cents(args.get("amount"))
            orders = [self._order({"order_id": oid}) for oid in ids]
            done = entry.done_items if entry is not None else set()
            todo = [order for order in orders if order.id not in done]
            for order in todo:
                if order.refunded_cents + cents > order.total_cents or cents <= 0:
                    raise Rejected(f"refund of {money(cents)} not allowed on order {order.id}")
            for applied, order in enumerate(todo):
                if fail_after is not None and applied >= fail_after:
                    raise PartialFailure(f"batch stopped after {applied} of {len(todo)} orders")
                self._refund_one(order, cents, request_id)
                done.add(order.id)
            return {"refunded_orders": [order.id for order in orders], "amount": money(cents)}

        if tool == "add_credit":
            customer, cents = self._customer(args), to_cents(args.get("amount"))
            if cents <= 0:
                raise Rejected("amount must be positive")
            customer.balance_cents += cents
            fields = {"customer_id": customer.id, "amount_cents": cents}
            self.ledger.record(now, "add_credit", fields, request_id)
            return {"credit_id": self._next_id("K"), "balance": money(customer.balance_cents)}

        if tool == "create_ticket":
            self._refuse_expired(args)
            customer = self._customer(args)
            category = self._choice(args, "category", catalog.TICKET_CATEGORIES)
            ticket = {
                "ticket_id": self._next_id("T"),
                "customer_id": customer.id,
                "category": category,
                "subject": str(args.get("subject", "")),
                "created_at": now,
                **self._reference(args),
            }
            self.records["ticket"].append(ticket)
            fields = {"customer_id": customer.id, "category": category}
            self.ledger.record(now, "create_ticket", fields, request_id)
            return {"ticket": dict(ticket)}

        if tool in ("send_email", "send_sms"):
            self._refuse_expired(args)
            customer = self._customer(args)
            allowed = catalog.EMAIL_TEMPLATES if tool == "send_email" else catalog.SMS_TEMPLATES
            template = self._choice(args, "template", allowed)
            kind = "email" if tool == "send_email" else "sms"
            message = {
                "message_id": self._next_id("M"),
                "customer_id": customer.id,
                "template": template,
                "created_at": now,
                **self._reference(args),
            }
            self.records[kind].append(message)
            self.ledger.record(
                now, tool, {"customer_id": customer.id, "template": template}, request_id
            )
            return {kind: dict(message)}

        if tool == "set_address":
            order = self._order(args)
            address = " ".join(str(args.get("address", "")).split())
            if not address:
                raise Rejected("address must not be empty")
            if normalise_text(address) != normalise_text(order.address):
                order.address = address
                fields = {"order_id": order.id, "address": normalise_text(address)}
                self.ledger.record(now, "set_address", fields, request_id)
            return {"order": order.view()}

        order = self._order(args)  # cancel_order
        if order.status != "cancelled":
            order.status = "cancelled"
            self.ledger.record(now, "cancel_order", {"order_id": order.id}, request_id)
        return {"order": order.view()}
