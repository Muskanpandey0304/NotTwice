# 0013: Match identifying values exactly, unless the contract says otherwise

- **Status:** accepted
- **Date:** 2026-12-15

## Context

The identity rule ignored capitals and read any number-like text as a number, in every field. So accounts "00123" and "123", versions "1.10" and "1.1", and IDs that differ only in capitals were one action, and the second one could be held back as a retry.

The looseness was there to catch a retry that is written differently. In the recorded runs the model asked for the same action again 568 times and never wrote an identifying value differently.

## Decision

Values match exactly, apart from spaces and the way a number is written. A contract loosens this field by field: `numbers` reads text as a number, and `ignore_case` ignores capitals. Both adapters set `numbers` themselves for arguments declared as numbers, by a type annotation or an input schema. In a lookup, an item that matches only loosely is taken neither as the action nor as proof that it is missing: a person decides.

The alternative was to keep the loose rule and ask a person whenever the exact forms differ. That needs the journal to keep a second, loose identity, for a case the runs never showed.

## Consequences

- Values that only look alike are separate actions.
- A retry that rewrites a value, "C17" as "c17", is treated as a new action. Where that can happen, set `ignore_case` or `numbers` for the field.
- The lab's contracts set both for every identifying field, so the recorded results do not change.
- A journal written before this change does not recognise a value with capitals. Settle its open actions before upgrading.
