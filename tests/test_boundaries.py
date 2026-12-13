"""Import rules from docs/ARCHITECTURE.md, decisions D1 and D11.

- nottwice.core imports only the standard library and nottwice.core itself, so the guard
  cannot read the lab's records and installs with no dependencies.
- nottwice.sim imports nothing from the guard, the adapters, the agent or the bench, so the
  simulated world cannot depend on the thing it is used to test.
"""

from __future__ import annotations

import ast
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
PACKAGE = SRC / "nottwice"

SIM_FORBIDDEN = (
    "nottwice.core",
    "nottwice.adapters",
    "nottwice.agent",
    "nottwice.bench",
    "nottwice.cli",
)

Rule = Callable[[str], bool]
"""Returns True when a module may import the given absolute module name."""


def _within(name: str, package: str) -> bool:
    return name == package or name.startswith(package + ".")


def core_allows(name: str) -> bool:
    top = name.partition(".")[0]
    return top in sys.stdlib_module_names or _within(name, "nottwice.core")


def sim_allows(name: str) -> bool:
    return not any(_within(name, forbidden) for forbidden in SIM_FORBIDDEN)


def _resolve(node: ast.ImportFrom, package: str) -> str:
    """Absolute name of the module in `from <module> import ...`."""
    if node.level == 0:
        return node.module or ""
    parts = package.split(".")
    up = node.level - 1
    if up >= len(parts):
        raise ValueError(f"relative import climbs above the top package from {package}")
    base = ".".join(parts[: len(parts) - up])
    return f"{base}.{node.module}" if node.module else base


def imported_names(source: str, module: str, is_package: bool) -> Iterator[tuple[int, str]]:
    """Yield (line, absolute name) for everything the code of `module` imports.

    For `from X import y` both X and X.y are yielded, because y may be a submodule.
    """
    package = module if is_package else module.rpartition(".")[0]
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            base = _resolve(node, package)
            yield node.lineno, base
            for alias in node.names:
                if alias.name != "*":
                    yield node.lineno, f"{base}.{alias.name}"


def violations(source: str, module: str, allows: Rule, is_package: bool = False) -> list[str]:
    return [
        f"{module}:{line} imports {name}"
        for line, name in imported_names(source, module, is_package)
        if not allows(name)
    ]


def source_files(package_dir: Path) -> list[tuple[Path, str, bool]]:
    """(path, module name, is_package) for every .py file under package_dir."""
    files: list[tuple[Path, str, bool]] = []
    for path in sorted(package_dir.rglob("*.py")):
        parts = path.relative_to(SRC).with_suffix("").parts
        is_package = parts[-1] == "__init__"
        module = ".".join(parts[:-1] if is_package else parts)
        files.append((path, module, is_package))
    return files


@pytest.mark.parametrize(("package", "allows"), [("core", core_allows), ("sim", sim_allows)])
def test_package_follows_its_import_rule(package: str, allows: Rule) -> None:
    files = source_files(PACKAGE / package)
    assert files, f"no source files under {PACKAGE / package}: the check would pass vacuously"
    found = [
        problem
        for path, module, is_package in files
        for problem in violations(path.read_text(encoding="utf-8"), module, allows, is_package)
    ]
    assert found == []


CORE_MODULE = "nottwice.core.guard"
SIM_MODULE = "nottwice.sim.shop"


@pytest.mark.parametrize(
    ("source", "module", "allows", "clean"),
    [
        pytest.param(
            "import sqlite3\nfrom . import states", CORE_MODULE, core_allows, True, id="core-ok"
        ),
        pytest.param("import yaml", CORE_MODULE, core_allows, False, id="core-third-party"),
        pytest.param(
            "from nottwice.sim import clock", CORE_MODULE, core_allows, False, id="core-abs-lab"
        ),
        pytest.param("from ..sim import clock", CORE_MODULE, core_allows, False, id="core-rel-lab"),
        pytest.param("from .. import sim", CORE_MODULE, core_allows, False, id="core-rel-parent"),
        pytest.param(
            "import random\nfrom .clock import Clock", SIM_MODULE, sim_allows, True, id="sim-ok"
        ),
        pytest.param("from nottwice import core", SIM_MODULE, sim_allows, False, id="sim-guard"),
        pytest.param("from ..bench import grader", SIM_MODULE, sim_allows, False, id="sim-bench"),
    ],
)
def test_checker_catches_broken_rules(source: str, module: str, allows: Rule, clean: bool) -> None:
    assert (violations(source, module, allows) == []) is clean
