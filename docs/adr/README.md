# Decision records

All decisions are listed in [ARCHITECTURE.md, section 10](../ARCHITECTURE.md#10-design-decisions). Each decision made after the first design gets a short file here: copy [0000-template.md](0000-template.md) and give it the next number. Never edit an accepted record; write a new one that replaces it.

| # | Decision | Status |
|---|---|---|
| [0001](0001-guard-core-standard-library-only.md) | The guard core uses only the standard library (D11) | accepted |
| [0002](0002-toml-and-a-standard-library-lab.md) | TOML configs and a standard-library lab (D12) | accepted |
| [0003](0003-static-html-inspector.md) | A static HTML inspector instead of a Streamlit app (D13) | accepted |
| [0004](0004-retry-escalated-keyed-actions.md) | Retry escalated Keyed and Natural actions on a later call (D14) | accepted |
| [0005](0005-recover-text-tool-calls.md) | Read tool calls written as text, cap reply length, time out per run (D15) | accepted |
| [0006](0006-pilot-prompt-and-receipt-wording.md) | Prompt, reminder and receipt wording from the pilot (D16) | accepted |
| [0007](0007-resend-only-with-proof.md) | An empty lookup goes to a person unless the contract allows a resend (D17) | accepted |
| [0008](0008-check-the-final-status.md) | Check the agent's final status against the journal (D18) | accepted |
| [0009](0009-hints-suggest-never-decide.md) | MCP tool hints suggest contracts and never decide them (D19) | accepted |
| [0010](0010-resend-after-an-expiry.md) | Resend after an empty lookup when the service enforces an expiry (D20) | accepted |
| [0011](0011-trust-only-a-recent-empty-lookup.md) | Trust an empty lookup only if it says it is recent enough (D21) | accepted |
| [0012](0012-replay-only-within-a-named-task.md) | Replay finished actions only within a named task (D22) | accepted |
| [0013](0013-match-exactly-unless-the-contract-says-otherwise.md) | Match identifying values exactly unless the contract says otherwise (D23) | accepted |
| [0014](0014-an-unread-lookup-reply-is-not-proof.md) | An unread lookup reply is never taken for "not found" (D24) | accepted |
| [0015](0015-a-call-id-marks-a-call-run-again.md) | A call ID from the caller marks one call that is run again (D25) | accepted |
| [0016](0016-an-action-belongs-to-the-worker-carrying-it-out.md) | An action belongs to the worker carrying it out (D26) | accepted |
| [0017](0017-calls-for-one-action-take-turns.md) | Calls for one action take turns, and calls for other actions run at the same time (D27) | accepted |
| [0018](0018-redacted-arguments-and-pruning.md) | Redacted arguments stay in memory, and pruning never reuses a key (D28) | accepted |
| [0019](0019-alerts-and-reconnecting.md) | Tell a person at once, and let the proxy connect again (D29) | accepted |
