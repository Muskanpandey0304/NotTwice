# 0001: The guard core uses only the standard library

- **Status:** accepted
- **Date:** 2026-12-13

## Context

The guard (`nottwice.core`) is the product. The rest of the repository is a lab for measuring it. People should be able to add the guard to an agent without pulling in the lab's packages. The guard's protocol is also small enough to audit, and its needs (SQLite, hashing, JSON, dataclasses) are all in the Python standard library.

## Decision

`nottwice.core` imports only the Python standard library and its own modules. `pyproject.toml` lists no runtime dependencies. Lab-side packages are added as optional extras when they are first used. `tests/test_boundaries.py` checks this on every CI run.

## Consequences

- Installing `nottwice` adds nothing else to an environment.
- Validation and configuration in the core are written with dataclasses, not pydantic.
- The MCP proxy needs the `mcp` package, so it lives in `nottwice.adapters`, behind an optional extra.
