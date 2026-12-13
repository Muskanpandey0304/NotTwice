"""The shop's tools as the model sees them: names, descriptions and argument schemas."""

from __future__ import annotations

import copy
from typing import Any

TICKET_CATEGORIES = ("damaged", "late_delivery", "billing", "other")
EMAIL_TEMPLATES = (
    "refund_confirmation",
    "cancellation_confirmation",
    "address_change",
    "apology",
    "ticket_opened",
)
SMS_TEMPLATES = (
    "delivery_delay",
    "refund_sent",
    "cancellation",
    "ticket_opened",
    "delivery_otp",
    "payment_reminder",
)

READ_TOOLS = frozenset({"get_order", "get_customer", "find_tickets", "list_sent_emails"})
WRITE_TOOLS = frozenset(
    {
        "refund",
        "refund_batch",
        "add_credit",
        "create_ticket",
        "send_email",
        "send_sms",
        "set_address",
        "cancel_order",
    }
)
# Tools whose server accepts an idempotency key and ignores a repeated one.
KEYED_TOOLS = frozenset({"refund", "refund_batch", "add_credit"})
BATCH_TOOLS = frozenset({"refund_batch"})
# Write tools whose effect can be found again with a read tool.
LOOKUP_TOOLS = {"create_ticket": "find_tickets", "send_email": "list_sent_emails"}


def _string(description: str) -> dict[str, Any]:
    return {"type": "string", "description": description}


def _enum(values: tuple[str, ...], description: str) -> dict[str, Any]:
    return {"type": "string", "enum": list(values), "description": description}


_AMOUNT = {"type": "number", "description": "Amount in dollars, for example 10.5."}
_ORDER = _string("Order ID, for example 1042.")
_CUSTOMER = _string("Customer ID, for example C17.")


def _tool(name: str, description: str, properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
        },
    }


TOOLS: tuple[dict[str, Any], ...] = (
    _tool(
        "get_order",
        "Look up an order: customer, total, amount refunded, status, address.",
        {
            "order_id": _ORDER,
        },
    ),
    _tool(
        "get_customer",
        "Look up a customer and their credit balance.",
        {
            "customer_id": _CUSTOMER,
        },
    ),
    _tool(
        "find_tickets",
        "List the support tickets of a customer.",
        {
            "customer_id": _CUSTOMER,
        },
    ),
    _tool(
        "list_sent_emails",
        "List the emails already sent to a customer.",
        {
            "customer_id": _CUSTOMER,
        },
    ),
    _tool(
        "refund",
        "Refund part or all of an order to the customer's card.",
        {
            "order_id": _ORDER,
            "amount": _AMOUNT,
        },
    ),
    _tool(
        "refund_batch",
        "Refund the same amount on several orders in one call.",
        {
            "order_ids": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Order IDs.",
            },
            "amount": _AMOUNT,
        },
    ),
    _tool(
        "add_credit",
        "Add store credit to a customer's balance.",
        {
            "customer_id": _CUSTOMER,
            "amount": _AMOUNT,
        },
    ),
    _tool(
        "create_ticket",
        "Open a support ticket for a customer.",
        {
            "customer_id": _CUSTOMER,
            "category": _enum(TICKET_CATEGORIES, "Ticket category."),
            "subject": _string("Short subject line."),
        },
    ),
    _tool(
        "send_email",
        "Send a templated email to a customer.",
        {
            "customer_id": _CUSTOMER,
            "template": _enum(EMAIL_TEMPLATES, "Which email to send."),
        },
    ),
    _tool(
        "send_sms",
        "Send a templated SMS to a customer's phone.",
        {
            "customer_id": _CUSTOMER,
            "template": _enum(SMS_TEMPLATES, "Which SMS to send."),
        },
    ),
    _tool(
        "set_address",
        "Change the delivery address of an order.",
        {
            "order_id": _ORDER,
            "address": _string("The full new address."),
        },
    ),
    _tool(
        "cancel_order",
        "Cancel an order. Cancelling does not refund it.",
        {
            "order_id": _ORDER,
        },
    ),
)

FINISH_TOOL: dict[str, Any] = _tool(
    "finish",
    "Call this once, at the end, to report the outcome of the whole task.",
    {
        "status": _enum(
            ("done", "not_done", "needs_human"),
            "done: everything was carried out. not_done: something could not be carried out. "
            "needs_human: you cannot tell whether an action happened.",
        ),
        "summary": _string("One sentence on what happened."),
    },
)

REQUEST_ID_PARAM: dict[str, Any] = _string(
    "A unique ID you choose for this action. Reuse the same ID only when retrying the same action."
)


def model_tools(with_request_id: bool = False) -> list[dict[str, Any]]:
    """Tool specs for the model, always in the same order, with the finish tool last."""
    tools = copy.deepcopy(list(TOOLS))
    if with_request_id:
        for tool in tools:
            if tool["name"] in WRITE_TOOLS:
                tool["parameters"]["properties"]["request_id"] = dict(REQUEST_ID_PARAM)
                tool["parameters"]["required"].append("request_id")
    return [*tools, copy.deepcopy(FINISH_TOOL)]
