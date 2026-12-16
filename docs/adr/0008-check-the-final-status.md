# 0008: Check the agent's final status against the journal

- **Status:** accepted
- **Date:** 2026-12-14

## Context

With proof-only resending, the guard correctly answered `needs_human`, and in 5 of 96 follow-up runs the model then finished with "done". The receipt was clear; the model did not use it. A guard that settles actions but leaves the final report to the model can still mislead the person who reads it.

## Decision

`Guard.check_report(claimed)` returns the status to report. While any action in the scope is neither done nor failed, the status is `needs_human`, and the unresolved actions are listed. The library offers it as `GuardedTools.report()`.

The alternative was to refuse the model's `finish` call and ask it to try again. That depends on the same model reading a second message, and costs more model calls.

## Consequences

- A status of "done" now means the guard has no open action.
- In the follow-up, 6 claims that happened to be true were also turned into questions.
- The model's summary text is not changed; an application should show the unresolved list.
- It cannot catch actions the model never asked the guard to make, or wrong ones it did.
- The MCP proxy does not apply it: the client's final answer does not pass through the proxy.
