# 0007: Resend after an empty lookup only if the contract allows it

- **Status:** accepted
- **Date:** 2026-12-14

## Context

All four failures of the full guard in the held-out run had one cause: a request timed out, the lookup found nothing after the settle time, the guard sent it again, and the first request arrived later. An empty lookup shows what has happened so far, not what will happen.

## Decision

`Lookup` gains `on_not_found`, which is `"ask"` by default: the action is escalated. `"resend"` sends once more and is meant for services that guarantee a late request can no longer run.

## Consequences

- Late arrivals no longer cause duplicates on lookup tools with the default.
- A request that really was lost now needs a person. In the [follow-up](../FOLLOWUP.md), 11 of 26 questions were of this kind.
- Fewer tasks finish without help (68% against 78% in the follow-up).
- The earlier experiments ran with the resend behaviour; their strategies keep it, so their results still reproduce.
