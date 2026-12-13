# 0006: Prompt, reminder and receipt wording from the pilot

- **Status:** accepted
- **Date:** 2026-12-13

## Context

The second pilot (60 runs, three local models) ran without errors, but showed four problems that came from the harness's wording rather than from the guard:

1. `qwen2.5:7b` often did things nobody asked for (extra SMS and emails, extra tickets): 8 of 20 runs.
2. When `llama3.2:3b` stopped without calling `finish`, the reminder "Please continue the task" made it repeat the action it had just done. Many of its duplicates, even with no fault, came from this.
3. `llama3.1:8b` often wrote a sentence and then `finish(...)` on its own line, which the text-call reader from ADR 0005 did not accept, so 9 of 20 runs never finished.
4. The guard's receipt for a new action said only "Done.", which did not tell a small model that it should not call the tool again.

## Decision

1. The system prompt says: do only what the task asks; do not send emails or SMS, open tickets, give credits or refunds, or change orders unless the task asks for it. Same for every strategy.
2. The reminder says: "You did not call a tool. If the task is complete, call the finish tool now. If something the task asked for is still left, do only that." Same for every strategy.
3. The text-call reader also accepts a call that is the whole last line after some prose (ignoring a stray leading dot or bullet). Same for every strategy.
4. The guard's receipt for a new, completed action says: "Done. Do not call it again unless the task asks for another one." This is part of the guard (S4 to S6).

## Consequences

- These changes come from the pilot and are made before the pre-registration is committed, which is what the pilot is for. The earlier pilots are kept in `results/pilot-v1` and `results/pilot-v2`.
- Change 4 makes the guard's receipts carry an instruction the baselines' plain API replies cannot. That is a deliberate part of the guard's design, and it is what the comparison measures.
