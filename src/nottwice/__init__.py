"""NotTwice: stop AI agents from doing the same action twice when a tool call fails.

Packages:
    core      the guard itself (the product); standard library only
    adapters  ways to use the guard: a Python decorator and an MCP proxy
    sim       the lab's simulated world: clock, shop, ledger, network, faults
    agent     the tool-calling agent loop and its model backends
    bench     tasks, strategies, grader, runner, statistics and reports

See docs/ARCHITECTURE.md.
"""

from .core import Blind, Guard, Journal, Keyed, Lookup, Natural, Receipt, Reply, SystemClock

__all__ = [
    "Blind",
    "Guard",
    "Journal",
    "Keyed",
    "Lookup",
    "Natural",
    "Receipt",
    "Reply",
    "SystemClock",
]
