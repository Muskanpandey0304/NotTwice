"""Turn results/runs.jsonl into tables, paired tests and the "price of safety" figure.

Every number in the README comes from here, so nothing is copied by hand.
"""

from __future__ import annotations

import csv
import html
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .grader import HARM, SAFE
from .runner import read_rows
from .stats import bootstrap_by_task, holm, mcnemar_exact, paired, wilson
from .strategies import STRATEGIES

Row = Mapping[str, Any]

METRICS: dict[str, tuple[str, Callable[[Row], bool]]] = {
    "exactly_once": ("exactly once", lambda r: r["outcome"] == "exactly_once"),
    "safe": ("safe (exactly once or correct escalation)", lambda r: r["outcome"] in SAFE),
    "harm": (
        "harm (duplicate, wrong effect or false done)",
        lambda r: r["outcome"] in HARM or "false_done" in r.get("flags", []),
    ),
    "duplicate": ("duplicate", lambda r: r["outcome"] == "duplicate"),
    "missed": ("missed", lambda r: r["outcome"] == "missed"),
    "escalated": ("asked a person", lambda r: r.get("claim") == "needs_human"),
    "blocked_repeat": (
        "blocked an intended repeat",
        lambda r: "blocked_repeat" in r.get("flags", []),
    ),
    "no_finish": ("never finished", lambda r: r["outcome"] == "no_finish"),
}


@dataclass(frozen=True)
class Cell:
    n: int
    k: int

    @property
    def rate(self) -> float:
        return self.k / self.n if self.n else 0.0

    def text(self) -> str:
        if not self.n:
            return "-"
        low, high = wilson(self.k, self.n)
        return f"{self.rate:.0%} ({low:.0%}-{high:.0%})"


def _strategy_order(strategy: str) -> int:
    return list(STRATEGIES).index(strategy) if strategy in STRATEGIES else 99


def summarise(rows: Sequence[Row]) -> dict[tuple[str, str], dict[str, Cell]]:
    groups: dict[tuple[str, str], list[Row]] = defaultdict(list)
    for row in rows:
        groups[(str(row["model"]), str(row["strategy"]))].append(row)
    return {
        key: {
            name: Cell(len(group), sum(test(r) for r in group))
            for name, (_, test) in METRICS.items()
        }
        for key, group in sorted(
            groups.items(), key=lambda kv: (kv[0][0], _strategy_order(kv[0][1]))
        )
    }


def build_report(results_dir: Path, *, title: str | None = None) -> Path:
    """Write summary.md, strategies.csv, faults.csv and price_of_safety.svg. Returns summary.md."""
    all_rows = read_rows(results_dir / "runs.jsonl")
    errors = [r for r in all_rows if r.get("outcome") == "error"]
    rows = [r for r in all_rows if r.get("outcome") != "error"]
    summary = summarise(rows)
    lines = [f"# {title or 'NotTwice results'}", ""]
    lines += [
        f"{len(rows)} graded runs from `{results_dir.name}/runs.jsonl`"
        + (f"; {len(errors)} runs ended in an error and are left out." if errors else "."),
        "",
        "Rates with 95% Wilson intervals. The headline intervals at the end resample tasks, "
        "because runs of the same task are not independent.",
        "",
    ]
    lines += _strategy_table(summary)
    lines += _fault_table(rows)
    lines += _paired_tests(rows)
    lines += _bootstrap_table(rows)
    lines += _family_table(rows)
    lines += ["", "![The price of safety](price_of_safety.svg)", ""]

    _write_csv(results_dir / "strategies.csv", summary)
    (results_dir / "price_of_safety.svg").write_text(price_of_safety_svg(summary), encoding="utf-8")
    path = results_dir / "summary.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def _strategy_table(summary: Mapping[tuple[str, str], Mapping[str, Cell]]) -> list[str]:
    columns = ["exactly_once", "safe", "harm", "duplicate", "missed", "escalated", "blocked_repeat"]
    lines = ["## By strategy", ""]
    lines.append("| model | strategy | runs | " + " | ".join(METRICS[c][0] for c in columns) + " |")
    lines.append("|---|---|---|" + "---|" * len(columns))
    for (model, strategy), cells in summary.items():
        name = f"{strategy} {STRATEGIES[strategy].name}" if strategy in STRATEGIES else strategy
        values = " | ".join(cells[c].text() for c in columns)
        lines.append(f"| {model} | {name} | {cells['safe'].n} | {values} |")
    return [*lines, ""]


def _fault_table(rows: Sequence[Row]) -> list[str]:
    faults = sorted({str(r["fault"]) for r in rows}, key=lambda f: int(f[1:]))
    groups: dict[tuple[str, str, str], list[Row]] = defaultdict(list)
    for row in rows:
        groups[(str(row["model"]), str(row["strategy"]), str(row["fault"]))].append(row)
    lines = ["## Duplicate rate by fault", ""]
    lines.append("| model | strategy | " + " | ".join(faults) + " |")
    lines.append("|---|---|" + "---|" * len(faults))
    keys = sorted({(m, s) for m, s, _ in groups}, key=lambda k: (k[0], _strategy_order(k[1])))
    for model, strategy in keys:
        cells = []
        for fault in faults:
            group = groups.get((model, strategy, fault), [])
            dup = sum(r["outcome"] == "duplicate" for r in group)
            cells.append(f"{dup}/{len(group)}" if group else "-")
        lines.append(f"| {model} | {strategy} | " + " | ".join(cells) + " |")
    return [*lines, ""]


def _paired_tests(rows: Sequence[Row]) -> list[str]:
    safe = METRICS["safe"][1]
    lines = ["## Paired comparisons with the full guard (S5)", ""]
    lines += [
        "Each pair is the same model, task, fault plan, seed and repeat under two strategies. "
        "b: only S5 was safe. c: only the other strategy was safe. Exact McNemar test, "
        "Holm-adjusted across comparisons.",
        "",
        "| model | compared with | pairs | b | c | p | p (Holm) |",
        "|---|---|---|---|---|---|---|",
    ]
    for model in sorted({str(r["model"]) for r in rows}):
        model_rows = [r for r in rows if r["model"] == model]
        others = sorted({str(r["strategy"]) for r in model_rows} - {"S5"}, key=_strategy_order)
        if "S5" not in {r["strategy"] for r in model_rows}:
            continue
        results = {other: paired(model_rows, "S5", other, safe) for other in others}
        p_values = {other: mcnemar_exact(b, c) for other, (_, b, c) in results.items()}
        adjusted = holm(p_values)
        for other in others:
            pairs, b, c = results[other]
            p, p_holm = p_values[other], adjusted[other]
            lines.append(f"| {model} | {other} | {pairs} | {b} | {c} | {p:.3g} | {p_holm:.3g} |")
    return [*lines, ""]


def _bootstrap_table(rows: Sequence[Row]) -> list[str]:
    safe, harm = METRICS["safe"][1], METRICS["harm"][1]
    lines = ["## Headline intervals, resampling tasks", ""]
    lines += ["| model | strategy | safe | harm |", "|---|---|---|---|"]
    groups: dict[tuple[str, str], list[Row]] = defaultdict(list)
    for row in rows:
        groups[(str(row["model"]), str(row["strategy"]))].append(row)
    for (model, strategy), group in sorted(
        groups.items(), key=lambda kv: (kv[0][0], _strategy_order(kv[0][1]))
    ):
        cells = []
        for test in (safe, harm):
            values = [float(test(r)) for r in group]
            scored = [{**r, "_value": v} for r, v in zip(group, values, strict=True)]
            low, high = bootstrap_by_task(scored, lambda r: float(r["_value"]))
            cells.append(f"{sum(values) / len(values):.0%} ({low:.0%}-{high:.0%})")
        lines.append(f"| {model} | {strategy} | {cells[0]} | {cells[1]} |")
    return [*lines, ""]


def _family_table(rows: Sequence[Row]) -> list[str]:
    safe = METRICS["safe"][1]
    families = sorted({str(r.get("family", "")) for r in rows})
    groups: dict[tuple[str, str], list[Row]] = defaultdict(list)
    for row in rows:
        groups[(str(row["strategy"]), str(row.get("family", "")))].append(row)
    lines = ["## Safe rate by task family (all models)", ""]
    lines.append("| strategy | " + " | ".join(families) + " |")
    lines.append("|---|" + "---|" * len(families))
    for strategy in sorted({s for s, _ in groups}, key=_strategy_order):
        cells = []
        for family in families:
            group = groups.get((strategy, family), [])
            cells.append(f"{sum(safe(r) for r in group) / len(group):.0%}" if group else "-")
        lines.append(f"| {strategy} | " + " | ".join(cells) + " |")
    return [*lines, ""]


def _write_csv(path: Path, summary: Mapping[tuple[str, str], Mapping[str, Cell]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        header = ["model", "strategy", "runs"]
        for name in METRICS:
            header += [f"{name}_rate", f"{name}_low", f"{name}_high"]
        writer.writerow(header)
        for (model, strategy), cells in summary.items():
            line: list[Any] = [model, strategy, cells["safe"].n]
            for name in METRICS:
                low, high = wilson(cells[name].k, cells[name].n)
                line += [f"{cells[name].rate:.4f}", f"{low:.4f}", f"{high:.4f}"]
            writer.writerow(line)


# ---- figure: the price of safety -----------------------------------------------------------

_STYLE = """
  .surface { fill: #ffffff; } .ink { fill: #191919; } .ink2 { fill: #666666; }
  .grid { stroke: #e7e7e7; stroke-width: 1; } .axis { stroke: #c2c2c2; stroke-width: 1; }
  .dot { fill: #257de0; stroke: #ffffff; stroke-width: 2; }
  text { font-family: system-ui, -apple-system, "Segoe UI", sans-serif; }
  @media (prefers-color-scheme: dark) {
    .surface { fill: #191919; } .ink { fill: #efefef; } .ink2 { fill: #9c9c9c; }
    .grid { stroke: #303030; } .axis { stroke: #474747; }
    .dot { fill: #338ced; stroke: #191919; }
  }
"""


def _nice_max(value: float) -> float:
    for top in (0.1, 0.2, 0.25, 0.4, 0.5, 0.6, 0.8, 1.0):
        if value <= top:
            return top
    return 1.0


def price_of_safety_svg(summary: Mapping[tuple[str, str], Mapping[str, Cell]]) -> str:
    """One small panel per model: escalation rate (x) against harm rate (y), one point per
    strategy, labelled directly. Lower and further left is better."""
    models = sorted({model for model, _ in summary})
    panel_w, panel_h, gap = 300, 260, 36
    left, right, top, bottom = 52, 16, 74, 52
    plot_width = left + len(models) * panel_w + (len(models) - 1) * gap + right
    width = max(plot_width, 460)  # the subtitle needs this much, even with one panel
    height = top + panel_h + bottom
    x_max = _nice_max(max((c["escalated"].rate for c in summary.values()), default=0.1) * 1.1)
    y_max = _nice_max(max((c["harm"].rate for c in summary.values()), default=0.1) * 1.1)
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="t d">',
        '<title id="t">The price of safety</title><desc id="d">For each model and strategy: '
        "share of runs that asked a person (x) against share of runs that caused harm (y). "
        "The tables in summary.md hold the same numbers.</desc>",
        f"<style>{_STYLE}</style>",
        f'<rect class="surface" width="{width}" height="{height}"/>',
        '<text class="ink" x="16" y="24" font-size="15" font-weight="600">'
        "The price of safety</text>",
        '<text class="ink2" x="16" y="42" font-size="12">'
        "Harm against how often the agent asked a person. Lower left is better.</text>",
    ]
    for index, model in enumerate(models):
        x0 = left + index * (panel_w + gap)
        parts.append(_panel(summary, model, x0, top, panel_w, panel_h, x_max, y_max))
    parts.append(
        f'<text class="ink2" x="{left + (plot_width - left - right) / 2}" y="{height - 12}" '
        'font-size="12" text-anchor="middle">Asked a person (share of runs)</text>'
    )
    parts.append(
        f'<text class="ink2" font-size="12" text-anchor="middle" '
        f'transform="translate(14 {top + panel_h / 2}) rotate(-90)">Harm (share of runs)</text>'
    )
    parts.append("</svg>")
    return "\n".join(parts)


def _panel(
    summary: Mapping[tuple[str, str], Mapping[str, Cell]],
    model: str,
    x0: float,
    y0: float,
    w: float,
    h: float,
    x_max: float,
    y_max: float,
) -> str:
    def sx(value: float) -> float:
        return x0 + value / x_max * w

    def sy(value: float) -> float:
        return y0 + h - value / y_max * h

    out = [
        f'<text class="ink" x="{x0}" y="{y0 - 6}" font-size="12" font-weight="600">'
        f"{html.escape(model)}</text>"
    ]
    for step in range(5):
        fx, fy = x_max * step / 4, y_max * step / 4
        out.append(
            f'<line class="grid" x1="{x0}" x2="{x0 + w}" y1="{sy(fy):.1f}" y2="{sy(fy):.1f}"/>'
        )
        out.append(
            f'<text class="ink2" x="{x0 - 6}" y="{sy(fy) + 4:.1f}" font-size="11" '
            f'text-anchor="end">{fy:.0%}</text>'
        )
        out.append(
            f'<text class="ink2" x="{sx(fx):.1f}" y="{y0 + h + 16}" font-size="11" '
            f'text-anchor="middle">{fx:.0%}</text>'
        )
    out.append(f'<line class="axis" x1="{x0}" x2="{x0 + w}" y1="{y0 + h}" y2="{y0 + h}"/>')

    points: dict[tuple[int, int], list[str]] = defaultdict(list)
    exact: dict[tuple[int, int], tuple[float, float]] = {}
    for (m, strategy), cells in summary.items():
        if m != model:
            continue
        x, y = cells["escalated"].rate, cells["harm"].rate
        key = (round(sx(x) / 6), round(sy(y) / 6))  # points closer than ~6px share a label
        points[key].append(strategy)
        exact.setdefault(key, (x, y))
    for key, strategies in sorted(points.items()):
        x, y = exact[key]
        names = sorted(strategies, key=_strategy_order)
        tip = "; ".join(
            f"{s} {STRATEGIES[s].name if s in STRATEGIES else ''}: "
            f"harm {summary[(model, s)]['harm'].rate:.0%}, "
            f"asked a person {summary[(model, s)]['escalated'].rate:.0%}"
            for s in names
        )
        out.append(
            f'<circle class="dot" cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="5">'
            f"<title>{html.escape(tip)}</title></circle>"
        )
        anchor, dx = ("end", -9) if sx(x) > x0 + w * 0.75 else ("start", 9)
        out.append(
            f'<text class="ink" x="{sx(x) + dx:.1f}" y="{sy(y) + 4:.1f}" font-size="11" '
            f'text-anchor="{anchor}">{" ".join(names)}</text>'
        )
    return "\n".join(out)
