"""The guard: contracts, action identity, journal, states, receipts and recovery.

Rule (docs/adr/0001): this package imports only the Python standard library and its own
modules. It never imports the lab (sim, agent, bench), so it cannot read the lab's records.
tests/test_boundaries.py enforces this.
"""

from .contracts import REDACTED, Blind, Contract, Keyed, Lookup, Natural
from .guard import Caller, Clock, Guard, IdentityMode, Reply, SystemClock, Transport
from .identity import canonical_value, identity_of
from .journal import Action, Journal
from .receipts import Alert, Receipt, Report
from .states import State

__all__ = [
    "REDACTED",
    "Action",
    "Alert",
    "Blind",
    "Caller",
    "Clock",
    "Contract",
    "Guard",
    "IdentityMode",
    "Journal",
    "Keyed",
    "Lookup",
    "Natural",
    "Receipt",
    "Reply",
    "Report",
    "State",
    "SystemClock",
    "Transport",
    "canonical_value",
    "identity_of",
]
