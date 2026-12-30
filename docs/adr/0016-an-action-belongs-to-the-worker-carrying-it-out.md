# 0016: An action belongs to the worker carrying it out

- **Status:** accepted
- **Date:** 2026-12-30

## Context

`recover()` settles the actions a process left unfinished when it died. It could not tell such an action from one that another worker, still running, was sending at that moment, because the journal did not say who was working on what. Two programs that share a journal file without naming a task share the scope `default` (the MCP proxy uses `mcp`). When the second started and called `recover()`, it took the first one's call in progress, marked it as interrupted and sent it again. The first then got its answer, found the action changed under it, and stopped with an error after the effect had happened. With a Keyed tool the resend carries the same key, so a service that honours keys is safe, but a Lookup tool that allows a resend could act twice.

A lease that runs out after a set time would not fit: a guarded call can wait for minutes (backoff, settle time), and a tool can take as long as it likes.

## Decision

Each Journal object is a worker with its own ID, and it holds an exclusive SQLite lock on a file of its own (`<journal>.workers/<id>.lock`) for as long as it is open. The operating system releases the lock when the process ends, however it ends. Every change of state records the worker that made it as the action's owner. An unfinished action whose owner still holds its lock is left alone: `recover()` skips it, and a call that asks for it is told that another worker is carrying it out, with nothing sent. A worker takes over an action only from an owner that no longer holds its lock, and every change of state checks that the action is still in the state the worker read, so two workers taking over at once cannot both send.

## Consequences

- A worker that starts up while another is sending no longer sends again, and the first one finishes normally.
- A crashed process is told apart from a running one as soon as it is gone, with no waiting and no clock.
- Journals made before this have no owners. Their unfinished actions count as left by a process that is gone, as before.
- A journal file gets a `.workers` folder beside it. A worker that dies leaves its lock file behind; the next worker that checks on it removes it.
- A test, or a program, that wants to act as a crashed process must close its journal: while it is open, the worker is alive.
- Like SQLite itself, this relies on file locks, so the journal must not be on a network file system.
