# 0009: MCP tool hints suggest contracts and never decide them

- **Status:** accepted
- **Date:** 2026-12-14

## Context

Writing a contract for every tool by hand is the main work of adopting the proxy. MCP servers can describe tools with `readOnlyHint` and `idempotentHint`, but the specification says clients must treat these as untrusted. A wrong `idempotentHint` turned into a `Natural` contract would make the guard resend and cause the duplicate it exists to prevent.

## Decision

`nottwice suggest-contracts` writes a draft. Every tool that does not say it only reads is `Blind`, the one contract that never sends twice. Hints and argument names appear as comments. Tools that say they only read are listed, not guarded, with a request to check.

## Consequences

- A draft used unchanged cannot cause a resend, but asks a person after every unclear outcome.
- A tool that falsely says it only reads is left unguarded if the person does not check.
- Free-text arguments are left out of `identify`, so a reworded retry is still recognised.
