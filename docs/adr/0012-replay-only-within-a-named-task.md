# 0012: Replay finished actions only within a named task

- **Status:** accepted
- **Date:** 2026-12-14

## Context

The occurrence rule replays a matching action from an earlier session, because that session is taken to be the same task before a crash. The function adapter and the MCP proxy used one scope for every run, so this was false: the same refund asked for on a later day was not carried out, and the agent was told it was done.

## Decision

A scope stands for one task only if the caller names it (`task=`, or `--task` on the proxy). Within a named task nothing changes. Without a name, an earlier run's action is replayed only if no caller was ever told it was done. One that was told is finished, and the new call is a new occurrence. An action whose outcome is unknown is held back in both cases.

A caller counts as told only if it could receive the answer: a call the client cancelled is not marked as shown.

The alternative was to require a name. A required name is easy to fill with a constant, which brings the silent drop back.

## Consequences

- An action repeated in a later run is carried out.
- Without a name, a task restarted after a crash repeats an action whose result the agent had already received. Naming the task prevents it.
- Behind the proxy a name covers everything the client asks of that proxy, so it suits only a proxy started for one task.
- The lab always names its task, so the recorded results do not change.
