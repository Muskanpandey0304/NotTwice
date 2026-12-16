# 0011: Trust an empty lookup only if it says it is recent enough

- **Status:** accepted
- **Date:** 2026-12-14

## Context

With an enforced expiry (ADR 0010), an empty lookup is proof that nothing happened only if the lookup is up to date. A lookup that lags behind writes by more than the settle time gives the same empty answer for an action that did happen, and the guard sends it twice. The scripted agents showed this: 5 of 5 duplicates under stale lookups.

## Decision

A `Lookup` contract may name `as_of_field`, a field of the lookup reply that says up to what time, on the guard's clock, the answer is complete. An empty answer counts only if that time, less the allowed clock skew, is at or after the last moment the request could have run. An older answer is read again after waiting about as long as it lags, at most `settle_seconds` at a time and `max_looks` times in all. If none is recent enough, or the reply has no such field, a person decides.

The alternative was to wait longer and look again without any time from the service. That lowers the risk but proves nothing, because no wait is known to be long enough.

## Consequences

- Lag no longer causes duplicates where the service reports the time truthfully.
- The guard cannot check that report. A service that states a newer time than it has read is trusted.
- A slow lookup now costs waiting time, and a very slow one a question.
- Without `as_of_field` the behaviour is as before.
