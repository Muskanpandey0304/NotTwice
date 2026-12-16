# 0010: Resend after an empty lookup when the service enforces an expiry

- **Status:** accepted
- **Date:** 2026-12-14

## Context

Proof-only resending (ADR 0007) asks a person whenever a lookup finds nothing, including when the request was simply lost. In the follow-up, 11 of 26 questions were of that kind. The guard cannot tell a lost request from a late one, unless a late one can no longer run.

## Decision

A `Lookup` contract may name two arguments the service supports. `ref_param` carries the guard's action ID, which the service stores and returns in lookups. `expiry_param` carries a deadline, `expires_after` seconds after sending, past which the service refuses the request. The lookup comes after the deadline, so finding nothing is proof, and the guard resends.

If a matching item comes back without the reference field at all, the service is not doing its part, and the guard asks a person.

## Consequences

- A lost request is resent without a person. In both tests no lookup tool needed one, and nothing was duplicated, with a simulated shop that enforces the expiry.
- It depends on the service. The guard cannot check that an expiry is enforced.
- Lookups must show a write within `settle_seconds - expires_after`, and clock skew must fit in the same margin. Stale lookups cause duplicates again.
- Where a service accepts idempotency keys, `Keyed` is simpler and stronger.
