# 0005: Read tool calls written as text, cap reply length, and time out per run

- **Status:** accepted
- **Date:** 2026-12-13

## Context

The first pilot showed two problems with local models.

1. `llama3.1:8b` often wrote a tool call as plain text instead of a structured call, for example `finish(status="done", summary="...")` or `{"name": "refund", "parameters": {...}}`. The loop saw no tool call, so 4 of its first 5 runs ended as "never finished", although the model had done the task. That measures Ollama's tool-call formatting for Llama, not the guard.
2. One request ran past the 15-minute timeout, most likely a reply that kept generating, and the uncaught timeout stopped the whole grid.

## Decision

- If a reply has no structured tool call and its whole text (ignoring a code fence or a `<|python_tag|>` prefix) is exactly one call, in JSON form (`{"name": ..., "parameters" or "arguments": {...}}`) or call form (`name(key=value, ...)`), the Ollama backend reads it as that call. Text with anything around the call is left alone. The rule is the same under every strategy, and each run records how many calls it recovered (`text_tool_calls`).
- Each reply is capped at 1,024 tokens (`num_predict`); runs record how many replies hit the cap (`truncated_replies`).
- A request with no answer within 10 minutes is recorded as an error for that run, and the grid goes on. Only "Ollama cannot be reached" stops the grid.

## Consequences

- Models that format tool calls badly can still be compared on what the guard is about; how often they needed recovery is reported per model.
- The pilot is restarted from scratch, so every pilot run uses the same harness. This came from the pilot, before the pre-registration was written, as the pilot is meant to.
- A model that writes a malformed call in prose still fails, and that is counted as such.
