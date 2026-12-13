# 0002: TOML configs and a standard-library lab

- **Status:** accepted
- **Date:** 2026-12-13

## Context

The first design used YAML for tasks and experiments, pydantic for validation, typer for the command line, httpx to call Ollama, and SciPy for statistics. Each is a dependency to install and keep working, and D: had under 4 GB free. Python 3.11 reads TOML with `tomllib`, and everything else the lab needs (HTTP, statistics, SQLite, argument parsing) is small enough to write with the standard library.

## Decision

Tasks and experiments are TOML files. The lab, the runner, the statistics, the report and the command line use only the standard library. The only optional package is `mcp`, for the MCP proxy and shop.

## Consequences

- `uv sync` installs nothing at runtime; the experiments run on a clean Python 3.11.
- Wilson intervals, the exact McNemar test, Holm correction and the bootstrap are written by hand, and tested against known values.
- TOML inline tables must stay on one line, so long task entries are wide.
