"""The golden scripted grid, the report and the command line."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from nottwice.bench.experiments import load_experiment, scripted_grid
from nottwice.bench.runner import run_scripted
from nottwice.cli import GOLDEN, fingerprint, main

ROOT = Path(__file__).resolve().parents[1]


def test_scripted_grid_matches_the_golden_file() -> None:
    """Any change in behaviour shows up here. If the change is intended, update the file with
    `nottwice grid --write-golden` and explain why in the commit message."""
    experiment = scripted_grid()
    tasks = experiment.load_tasks()
    rows = run_scripted(experiment.specs(tasks), tasks)
    assert fingerprint(rows) == json.loads(GOLDEN.read_text(encoding="utf-8"))


def test_every_experiment_config_loads() -> None:
    for path in sorted((ROOT / "experiments").glob("*.toml")):
        experiment = load_experiment(path)
        assert experiment.specs(), path


def test_run_and_report_with_the_scripted_smoke_experiment(tmp_path: Path) -> None:
    out = tmp_path / "smoke"
    assert main(["run", str(ROOT / "experiments" / "scripted-smoke.toml"), "--out", str(out)]) == 0
    rows = (out / "runs.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(rows) == len(load_experiment(ROOT / "experiments" / "scripted-smoke.toml").specs())
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "## By strategy" in summary
    assert "## Paired comparisons" in summary
    ET.parse(out / "price_of_safety.svg")
    # Running again does nothing new: the grid is resumable.
    assert main(["run", str(ROOT / "experiments" / "scripted-smoke.toml"), "--out", str(out)]) == 0
    assert len((out / "runs.jsonl").read_text(encoding="utf-8").splitlines()) == len(rows)
    # A recorded run's timeline can be printed.
    first = json.loads(rows[0])["run_id"]
    assert main(["show", str(out / "runs" / first)]) == 0


def test_the_inspector_page_embeds_runs(tmp_path: Path) -> None:
    out = tmp_path / "index.html"
    assert main(["inspector", "--out", str(out)]) == 0
    page = out.read_text(encoding="utf-8")
    data = json.loads(page.split("const DATA = ", 1)[1].split(";\nconst SVGNS", 1)[0])
    assert {run["strategy"] for run in data["runs"]} == {"S2", "S5"}
    assert any(event[3] == "extra" for run in data["runs"] for event in run["events"])


@pytest.mark.parametrize("command", [["tasks"], ["tasks", "--held-out"], ["demo"]])
def test_commands_run(command: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main(command) == 0
    assert capsys.readouterr().out
