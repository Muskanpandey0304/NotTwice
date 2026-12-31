# 0019: Tell a person at once, and let the proxy connect again

- **Status:** accepted
- **Date:** 2026-12-31

## Context

An action that needs a person stayed in the journal until someone thought to run `nottwice unresolved`. Meanwhile the agent had been told to wait, and a customer could be waiting too.

The MCP proxy connected to its server once. When the server restarted, it forgot the proxy's HTTP session, and the proxy stopped with "Session not found"; a server it had started itself could not come back at all.

A third gap: after a worker crashed while sending, a retry of the same action found it half sent and answered `needs_human`, although nobody was sending it any more, until someone ran `recover()`.

## Decision

`Guard(on_needs_human=...)` is called once each time an action moves to escalated, with an `Alert`: the action's ID, its label from the identifying arguments only (so a message body or a redacted argument is not passed on), why, the task, and the time. It runs in the action's turn, and an error in it becomes a `guard.alert_failed` event, never an exception: telling someone must not change what the guard does. `nottwice.adapters.alerts.webhook(url)` posts the alert as JSON from a thread of its own, with a `text` field that chat webhooks show; the proxy takes `--alert-url`.

The proxy's connection lives in one task (`Link`), which opens a new session whenever the current one breaks, waiting from 1 up to 30 seconds between failed tries. The MCP library needs a connection to be opened and closed by the same task, so calls from other tasks borrow the session instead. A call that fails does not by itself mean the connection broke, and closing it would cut off other calls on it, so the link pings the server first and reconnects only if that fails too. A guarded call made while there is no connection waits up to 30 seconds, and then is an unknown outcome, not a failure: an earlier try of the same action may have reached the server.

A call that takes over an action left half sent by a worker that is gone now moves it to unknown and settles it, as `recover()` does. Holding the action's turn, and having taken it from a dead owner, it knows nobody else is sending it.

## Consequences

- A person hears of an action as soon as it needs them, in chat or anywhere a webhook reaches.
- An alert can be lost (the network, or the program ending mid-post); the journal still has the action.
- The proxy survives server restarts. A server that keeps state per session starts afresh, and the proxy's clients are not told.
- A Keyed call made across a restart is resent with its key once the server is back; other kinds settle as their contracts allow.
