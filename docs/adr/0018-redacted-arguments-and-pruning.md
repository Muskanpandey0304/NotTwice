# 0018: Redacted arguments stay in memory, and pruning never reuses a key

- **Status:** accepted
- **Date:** 2026-12-31

## Context

The journal kept every argument of every action, forever, in a file anyone on the machine could usually read. A card number, an email address or an access token passed to a tool sat there in plain text, and the file only grew.

The journal keeps arguments for a reason: after a crash it is the only place an action can be sent again from. And it keeps old actions for a reason too: an action's ID, and so a Keyed tool's idempotency key, is made from its scope, identity and occurrence number. Deleting the last occurrence of an action would let the next one get the same number, and so the same key, and a service that honours keys would then answer the new request with the old one's result without carrying it out.

## Decision

A contract's `redact` names arguments the journal must not keep. The journal stores `<redacted>` in their place, and the Guard keeps the values in memory until the action is done or failed. A resend uses them. If they are gone (another process, or after a crash), the action goes to a person rather than being sent without them, unless the agent calls for it again, and so gives them back. An argument that identifies an action or is used for a lookup cannot be redacted, since the guard reads those from the journal.

`Journal.prune(before)` (`nottwice prune --older-than DAYS`) deletes actions that are done or failed and unchanged since then, with their records. For each identity it deletes, it keeps the last occurrence number, under a hash of the scope and identity, in the table `pruned`, so the next action continues after it and gets a new ID and key.

A new journal file is created readable by its owner only; SQLite gives its `-wal` and `-shm` files the same permissions.

## Consequences

- Secrets named in `redact` never reach the disk. The price is that an action whose reply was lost cannot be resent after a crash without a person or a new call.
- Replies are covered by `redact_result` (added later in 0.2.0): named reply fields are kept out of the journal, while the caller that got the reply still sees them.
- A pruned action is forgotten: if an agent asks for it again, it is carried out again. The time given to `prune` must be longer than any task runs or retries.
- The `pruned` table grows by one short row per pruned identity, holding no argument values.
- File permissions apply to new journals on Linux and macOS. An existing file keeps its permissions; on Windows a file takes those of its folder.
