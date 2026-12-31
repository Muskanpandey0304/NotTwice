# Contributing

Thank you for helping. Issues and pull requests are both welcome: a bug report with the smallest call that shows it is as useful as a fix.

## Set up

Requires [uv](https://docs.astral.sh/uv/).

```
git clone https://github.com/Muskanpandey0304/NotTwice
cd NotTwice
uv sync --extra mcp --extra langgraph
```

## Before you open a pull request

CI runs these, and all must pass:

```
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

To see which lines the tests run, including those in the MCP proxy and shop, which the tests start as processes of their own (on Linux and macOS; on Windows those count as not run):

```
uv run coverage run -m pytest && uv run coverage combine && uv run coverage report
```

CI prints this report for every push, in the run's summary.

`uv run nottwice grid` must give the same counts as before unless your change means to alter them. The golden test (`tests/golden/scripted_grid.json`) fails if any count changes, so say in the pull request why it changed.

## How changes are made here

- **One change per pull request**, on its own branch from `main`.
- **A test that fails without the change.** For the guard, add a test in `tests/` that shows the problem first.
- **The guard core stays standard-library only.** `nottwice.core` imports nothing outside Python and itself ([ADR 0001](adr/0001-guard-core-standard-library-only.md)); `tests/test_boundaries.py` checks this.
- **A decision gets a record.** If a change decides how the guard behaves, copy [adr/0000-template.md](adr/0000-template.md) to the next number and add it to the list in [adr/README.md](adr/README.md).
- **Results are never edited by hand.** They come from `nottwice report`.

## Good first issues

- An adapter for another agent framework, following `src/nottwice/adapters/langgraph_node.py`
- Reconnecting the MCP proxy when a server reached by URL ends its HTTP session
- A contracts file for a real MCP server you use, with what you checked
