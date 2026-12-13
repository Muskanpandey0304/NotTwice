# 0004: Retry escalated Keyed and Natural actions on a later call

- **Status:** accepted
- **Date:** 2026-12-13

## Context

The scripted grid showed a full-guard run that asked a person when it did not need to. A refund took 160 seconds to commit. The guard retried with the same key until its 6 sends were used up (about 75 seconds), then escalated. When the agent asked again, the guard repeated "needs a person", although a resend with the same key is always safe: the server ignores a repeated key.

## Decision

When a call maps to an escalated action whose contract is `Keyed` or `Natural`, the guard resends it with the same key and a fresh budget of sends. `Blind` and `Lookup` actions stay escalated until a person settles them.

## Consequences

- Long delays on keyed tools end in "done" instead of a needless escalation, as soon as the agent asks again.
- The state machine gains ESCALATED -> SENDING, allowed only for these two contracts.
- An agent that keeps calling keeps the guard resending; each call is still capped at 6 sends.
