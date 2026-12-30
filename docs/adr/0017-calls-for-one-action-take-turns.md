# 0017: Calls for one action take turns, and calls for other actions run at the same time

- **Status:** accepted
- **Date:** 2026-12-31

## Context

GuardedTools and the MCP proxy each held one lock for the whole of every guarded call, so only one call was carried out at a time. A guarded call can take long: it sends the request, and after an unclear answer it may wait out a backoff (up to a minute by default) or a lookup's settle time. Meanwhile every other tool call waited, even one for an unrelated action. Behind a proxy serving several clients over HTTP, one slow server call held up all of them.

What has to take turns is narrower. For one action, deciding whether a call is a retry, recording the action and sending it must happen as one step, or two identical calls could both be sent. Calls for different actions share nothing that needs that. The journal itself is safe for several threads: each operation holds its lock and writes in a transaction.

One more thing depended on the single lock. When a caller stops waiting, the guard must count the receipt as not shown before a retry from that caller looks at it, or the retry is taken for a deliberate new request and sent again.

## Decision

The journal gives each action, by scope and identity, a turn that one thread holds at a time, and the guard holds it for the whole of a call for that action and while recovering it. Every Guard on one Journal shares these turns, so they also cover the proxy's guard per client. GuardedTools and the proxy drop their own locks, and `acall` runs on a pool of threads (`parallel`, 32 by default).

Waiting is the guard's business, in one place: an adapter passes a `Caller` to `Guard.call`, and calls `give_up()` when its caller stops waiting. The guard counts the receipt as shown only while the caller still waits, at the end of the call and within the action's turn. If the caller gives up just after that, `give_up` takes the receipt back before returning, so any retry the caller makes afterwards counts as a retry. A person's answer (`resolve_by_person`) is recorded outside the turn: the journal checks and changes the action in one transaction, and a tool that resolves its own action must not wait for itself.

## Consequences

- A slow call holds up only calls for the same action. Tests show two refunds of different orders through the proxy finishing together, where they took one after the other before.
- Two identical calls still never run at once. The second waits for the first, then sees it done and counts as a new request, as before.
- Your tools may now be called from several threads at once, for different actions. A tool that is not safe for that has to protect itself.
- The turns live in one process. Several processes on one journal are kept apart as before, by owners and the journal's transactions ([ADR 0016](0016-an-action-belongs-to-the-worker-carrying-it-out.md)).
