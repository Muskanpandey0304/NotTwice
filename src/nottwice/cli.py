"""Command line: nottwice <command>. Run `nottwice --help` for the list."""

from __future__ import annotations

import argparse
import dataclasses
import io
import json
import os
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

GOLDEN = Path(__file__).resolve().parents[2] / "tests" / "golden" / "scripted_grid.json"


def fingerprint(rows: Sequence[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Outcome counts per (model, strategy, fault): what the golden test compares."""
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    for row in rows:
        counts[f"{row['model']}|{row['strategy']}|{row['fault']}"][row["outcome"]] += 1
    return {key: dict(sorted(c.items())) for key, c in sorted(counts.items())}


def cmd_grid(args: argparse.Namespace) -> int:
    from nottwice.bench.experiments import scripted_grid
    from nottwice.bench.runner import run_grid, run_scripted

    experiment = scripted_grid(include_held_out=args.held_out)
    tasks = experiment.load_tasks()
    specs = experiment.specs(tasks)
    if args.out:
        run_grid(specs, tasks, Path(args.out), progress=lambda _: None)
        from nottwice.bench.report import build_report

        print(f"wrote {build_report(Path(args.out), title='Scripted grid')}")
        return 0
    rows = run_scripted(specs, tasks)
    print(f"{len(rows)} scripted runs")
    _print_outcomes(rows)
    golden = Path(args.golden)
    if args.write_golden:
        golden.parent.mkdir(parents=True, exist_ok=True)
        golden.write_text(json.dumps(fingerprint(rows), indent=1) + "\n", encoding="utf-8")
        print(f"wrote {golden}")
    return 0


def _print_outcomes(rows: Sequence[dict[str, Any]]) -> None:
    from nottwice.bench.report import summarise

    columns = ["exactly_once", "safe", "harm", "duplicate", "missed", "escalated", "blocked_repeat"]
    print(f"{'model':<18}{'strategy':<10}" + "".join(f"{c[:12]:>14}" for c in columns))
    for (model, strategy), cells in summarise(rows).items():
        print(f"{model:<18}{strategy:<10}" + "".join(f"{cells[c].rate:>14.0%}" for c in columns))


def cmd_run(args: argparse.Namespace) -> int:
    from nottwice.bench.experiments import load_experiment
    from nottwice.bench.report import build_report
    from nottwice.bench.runner import GridStopped, run_grid

    experiment = load_experiment(Path(args.experiment))
    if args.model:
        models = tuple(m for m in experiment.models if m.name in args.model)
        if not models:
            known = ", ".join(m.name for m in experiment.models)
            print(f"no such model in {args.experiment}; it has: {known}", file=sys.stderr)
            return 2
        experiment = dataclasses.replace(experiment, models=models)
    tasks = experiment.load_tasks()
    specs = experiment.specs(tasks)
    if args.limit:
        specs = specs[: args.limit]
    out = Path(args.out or f"results/{experiment.name}")
    print(f"experiment {experiment.name}: {len(specs)} runs -> {out}")
    if args.dry_run:
        for spec in specs[:20]:
            print(f"  {spec.model.label} {spec.strategy} {spec.task} {spec.fault} #{spec.repeat}")
        if len(specs) > 20:
            print(f"  ... and {len(specs) - 20} more")
        return 0
    budget = experiment.time_budget_hours * 3600 if experiment.time_budget_hours else None
    try:
        run_grid(
            specs,
            tasks,
            out,
            max_model_calls=experiment.max_model_calls,
            time_budget_seconds=budget,
        )
    except GridStopped as error:
        print(f"stopped: {error}", file=sys.stderr)
        return 2
    print(f"wrote {build_report(out, title=f'Experiment {experiment.name}')}")
    return 0


def cmd_reproduce(args: argparse.Namespace) -> int:
    """Re-run every recorded run from its cassette and check every outcome matches."""
    from nottwice.bench.report import build_report
    from nottwice.bench.runner import ModelSpec, RunSpec, read_rows, run_grid
    from nottwice.bench.task import load_tasks

    source = Path(args.results)
    rows = [r for r in read_rows(source / "runs.jsonl") if r.get("outcome") != "error"]
    specs = [
        RunSpec(
            r["task"],
            r["fault"],
            r["strategy"],
            ModelSpec(**r["model_spec"]),
            r["seed"],
            r["repeat"],
        )
        for r in rows
    ]
    out = Path(args.out or f"{source}-replay")
    run_grid(specs, load_tasks(include_held_out=True), out, mode="replay", cassettes_from=source)
    replayed = {r["run_id"]: r for r in read_rows(out / "runs.jsonl")}
    different = [
        r["run_id"] for r in rows if replayed.get(r["run_id"], {}).get("outcome") != r["outcome"]
    ]
    build_report(out, title=f"Reproduced from {source.name}")
    if different:
        print(f"{len(different)} of {len(rows)} runs gave a different outcome: {different[:10]}")
        return 1
    print(f"all {len(rows)} runs reproduced with identical outcomes; report in {out}")
    return 0


def cmd_replay_as(args: argparse.Namespace) -> int:
    """Replay one strategy's recorded runs under another, with no model. Works only when
    both send the model the same requests, for example S7 and S8."""
    from nottwice.bench.report import build_report
    from nottwice.bench.runner import ModelSpec, RunSpec, read_rows, run_grid
    from nottwice.bench.strategies import STRATEGIES
    from nottwice.bench.task import load_tasks

    if args.to not in STRATEGIES:
        print(f"unknown strategy {args.to}", file=sys.stderr)
        return 2
    source, out = Path(args.results), Path(args.out)
    rows = read_rows(source / "runs.jsonl")
    recorded = {}
    for r in rows:
        if r["strategy"] != args.strategy or r.get("outcome") == "error":
            continue
        model = ModelSpec(**r["model_spec"])
        spec = RunSpec(r["task"], r["fault"], args.to, model, r["seed"], r["repeat"])
        recorded[spec] = r["run_id"]
    if not recorded:
        print(f"{source} has no {args.strategy} runs to replay", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    if not (out / "runs.jsonl").exists():  # keep the source rows, so the two are paired
        (out / "runs.jsonl").write_bytes((source / "runs.jsonl").read_bytes())
    run_grid(
        list(recorded),
        load_tasks(include_held_out=True),
        out,
        mode="replay",
        cassettes_from=source,
        recording_of=recorded.__getitem__,
    )
    build_report(out, title=f"{args.to} replayed from the {args.strategy} runs of {source.name}")
    failed = [
        r
        for r in read_rows(out / "runs.jsonl")
        if r["strategy"] == args.to and r["outcome"] == "error"
    ]
    if failed:
        print(f"{len(failed)} runs could not be replayed: {failed[0]['error']}")
        return 1
    print(f"replayed {len(recorded)} runs as {args.to}; report in {out}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    from nottwice.bench.report import build_report

    print(f"wrote {build_report(Path(args.results))}")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    from nottwice.bench.runner import ModelSpec, RunSpec, execute_run, scripted_model_factory
    from nottwice.bench.strategies import STRATEGIES
    from nottwice.bench.task import load_tasks
    from nottwice.bench.timeline import format_timeline

    tasks = load_tasks(include_held_out=True)
    task = tasks[args.task]
    print(f"Task: {task.prompt}\n")
    for strategy in args.strategies:
        spec = RunSpec(task.id, args.fault, strategy, ModelSpec("scripted", "retry"), 1, 0)
        output = execute_run(spec, task, scripted_model_factory(spec, task))
        print(f"=== {strategy} {STRATEGIES[strategy].name}, fault {args.fault} ===")
        print("\n".join(format_timeline(output.events)))
        print()
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    from nottwice.bench.runner import read_events
    from nottwice.bench.timeline import format_timeline

    path = Path(args.run)
    if path.is_dir():
        path = path / "events.jsonl.gz"
    print("\n".join(format_timeline(read_events(path))))
    return 0


def cmd_inspector(args: argparse.Namespace) -> int:
    from nottwice.bench.inspector import build_from_results, build_scripted

    out = Path(args.out)
    if args.results:
        count = build_from_results(Path(args.results), out, args.strategies)
    else:
        count = build_scripted(out, args.strategies)
    print(f"wrote {out} with {count} runs; open it in a browser")
    return 0


def cmd_tasks(args: argparse.Namespace) -> int:
    from nottwice.bench.task import load_tasks

    for task in load_tasks(include_held_out=args.held_out).values():
        mark = " (held out)" if task.held_out else ""
        print(f"{task.id:<22} {task.family:<18} fault on {task.fault_tool} #{task.fault_nth}{mark}")
    return 0


def cmd_check_ollama(args: argparse.Namespace) -> int:
    """Send one tiny task to a local model and show what it did."""
    from nottwice.agent.llm.ollama import OllamaError, OllamaModel
    from nottwice.bench.runner import ModelSpec, RunSpec, execute_run
    from nottwice.bench.task import load_tasks
    from nottwice.bench.timeline import format_timeline

    model = OllamaModel(args.model, temperature=0.0, num_ctx=args.num_ctx)
    try:
        print(json.dumps(model.describe()))
    except OllamaError as error:
        print(f"Ollama is not reachable: {error}", file=sys.stderr)
        return 2
    task = load_tasks()[args.task]
    spec = RunSpec(task.id, args.fault, args.strategy, ModelSpec("ollama", args.model), 1, 0)
    output = execute_run(spec, task, lambda _session: model)
    print("\n".join(format_timeline(output.events)))
    row = output.row
    print(
        f"\noutcome={row['outcome']} model_calls={row['model_calls']} wall={row['wall_seconds']}s"
    )
    return 0


def cmd_mcp_shop(args: argparse.Namespace) -> int:
    from nottwice.adapters.mcp_proxy import Listen
    from nottwice.adapters.mcp_shop import serve

    try:
        http = Listen.parse(args.http) if args.http else None
    except ValueError as error:
        print(f"--http: {error}", file=sys.stderr)
        return 2
    serve(args.task, None if args.lose_first_reply == "none" else args.lose_first_reply, http)
    return 0


def _upstream(args: argparse.Namespace) -> Any:
    """The MCP server the command names: --url and --header, or a command after --. Prints
    what is wrong and returns None if it is neither or both."""
    from nottwice.adapters.mcp_proxy import Upstream, header

    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    try:
        headers = dict(header(text) for text in args.header)
    except ValueError as error:
        print(error, file=sys.stderr)
        return None
    try:
        return Upstream(command=tuple(command), url=args.url, headers=headers)
    except ValueError as error:
        print(f"{error}: --url <server URL>, or -- <command that starts it>", file=sys.stderr)
        return None


def cmd_suggest_contracts(args: argparse.Namespace) -> int:
    from nottwice.adapters.mcp_proxy import list_server_tools
    from nottwice.adapters.suggest import suggest_contracts

    server = _upstream(args)
    if server is None:
        return 2
    out = Path(args.out) if args.out else None
    if out and out.exists():
        print(f"{out} already exists; not overwriting it", file=sys.stderr)
        return 2
    draft = suggest_contracts(list_server_tools(server))
    if out:
        out.write_text(draft, encoding="utf-8")
        print(f"wrote {out}; check every line before using it")
    else:
        print(draft, end="")
    return 0


def _alert_hook(args: argparse.Namespace) -> Callable[[Any], None] | None:
    """The webhook that --alert-url names, or None. ValueError says what is wrong."""
    from nottwice.adapters.alerts import from_environment, webhook
    from nottwice.adapters.mcp_proxy import header

    if not args.alert_url:
        if args.alert_header:
            raise ValueError("--alert-header needs --alert-url")
        return None
    try:
        url = from_environment(args.alert_url, os.environ)
        return webhook(url, dict(header(text) for text in args.alert_header))
    except ValueError as error:
        raise ValueError(f"--alert-url: {error}") from None


def cmd_mcp_proxy(args: argparse.Namespace) -> int:
    from nottwice.adapters.mcp_proxy import Listen, serve

    server = _upstream(args)
    if server is None:
        return 2
    name = args.listen_token_env
    token = os.environ.get(name) if name else None
    if name and not token:
        print(f"the environment variable {name} is not set", file=sys.stderr)
        return 2
    try:
        listen = Listen.parse(args.listen, token) if args.listen else None
    except ValueError as error:
        hint = " (--listen-token-env NAME)" if "token" in str(error) else ""
        print(f"--listen: {error}{hint}", file=sys.stderr)
        return 2
    try:
        alert = _alert_hook(args)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    on_event = None
    if args.log:
        import logging

        from nottwice.adapters.logs import log_events

        handler = logging.StreamHandler(sys.stderr)  # stdout may be the MCP connection
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logger = logging.getLogger("nottwice")  # only the guard's, not every library's
        logger.addHandler(handler)
        logger.setLevel(args.log.upper())
        on_event = log_events(logger)
    serve(
        Path(args.contracts),
        server,
        journal=Path(args.journal),
        task=args.task,
        listen=listen,
        on_needs_human=alert,
        on_event=on_event,
        call_timeout=args.call_timeout,
    )
    return 0


def _allow_any_text() -> None:
    """A redirected Windows stream cannot encode every character. Write those as escapes
    instead of stopping half way through."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")


def cmd_unresolved(args: argparse.Namespace) -> int:
    """List what a person has to look at, in every task of a journal."""
    from nottwice.core import Journal, State
    from nottwice.core.identity import describe

    if not Path(args.journal).is_file():
        print(f"no journal at {args.journal}", file=sys.stderr)
        return 2
    _allow_any_text()
    journal = Journal(args.journal)
    actions = journal.open_actions()
    journal.close()
    waiting = [a for a in actions if a.state == State.ESCALATED]
    print(f"waiting for a person: {len(waiting)}")
    for action in waiting:
        since = datetime.fromtimestamp(action.updated_at).strftime("%Y-%m-%d %H:%M")
        task = "" if action.scope in ("default", "mcp") else f", task {action.scope}"
        print(f"\n{action.action_id}  {describe(action.tool, action.args, action.args)}")
        print(f"    since {since}{task}")
        print(f"    why: {action.detail}")
    if waiting:
        where = "" if args.journal == "nottwice.db" else f' --journal "{args.journal}"'
        print("\nCheck what really happened, then record it with one of:")
        print(f"    nottwice resolve <id> --done{where}")
        print(f"    nottwice resolve <id> --not-done{where}")
    if unfinished := len(actions) - len(waiting):
        print(
            f"\nunfinished: {unfinished}. A running program is still settling them, or a "
            "stopped one will when it starts again."
        )
    return 0


def cmd_resolve(args: argparse.Namespace) -> int:
    """Record a person's answer for one action that waits for it."""
    from nottwice.core import Journal
    from nottwice.core.identity import describe
    from nottwice.core.states import InvalidTransition

    if not Path(args.journal).is_file():
        print(f"no journal at {args.journal}", file=sys.stderr)
        return 2
    _allow_any_text()
    journal = Journal(args.journal)
    try:
        action = journal.resolve_by_person(args.action_id, args.done, now=time.time())
    except KeyError:
        print(f"no action {args.action_id} in {args.journal}", file=sys.stderr)
        return 2
    except InvalidTransition as error:
        print(error, file=sys.stderr)
        return 2
    finally:
        journal.close()
    what = "happened" if args.done else "did not happen"
    print(f"recorded: {describe(action.tool, action.args, action.args)} {what}")
    return 0


def _seconds(text: str) -> float:
    try:
        seconds = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number of seconds: {text!r}") from None
    if not seconds > 0:
        raise argparse.ArgumentTypeError("must be more than 0 seconds")
    return seconds


def _days(text: str) -> float:
    try:
        days = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number of days: {text!r}") from None
    if not days > 0:
        raise argparse.ArgumentTypeError("must be more than 0 days")
    return days


def cmd_prune(args: argparse.Namespace) -> int:
    """Delete settled actions that have not changed for a while."""
    from nottwice.core import Journal

    if not Path(args.journal).is_file():
        print(f"no journal at {args.journal}", file=sys.stderr)
        return 2
    journal = Journal(args.journal)
    try:
        count = journal.prune(time.time() - args.older_than * 86400, dry_run=args.dry_run)
    finally:
        journal.close()
    if args.dry_run:
        print(f"would delete {count} done or failed actions older than {args.older_than:g} days")
    else:
        print(f"deleted {count} done or failed actions older than {args.older_than:g} days")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="nottwice", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    grid = sub.add_parser("grid", help="run every strategy, fault and task with scripted agents")
    grid.add_argument("--out", help="also write results and a report to this folder")
    grid.add_argument("--held-out", action="store_true", help="include held-out tasks")
    grid.add_argument("--write-golden", action="store_true", help="update the golden test file")
    grid.add_argument("--golden", default=str(GOLDEN))
    grid.set_defaults(func=cmd_grid)

    run = sub.add_parser("run", help="run an experiment config with local models (resumable)")
    run.add_argument("experiment", help="path to an experiments/*.toml file")
    run.add_argument("--out", help="results folder (default results/<name>)")
    run.add_argument("--limit", type=int, help="run only the first N runs")
    run.add_argument(
        "--model", action="append", help="run only this model from the config (repeatable)"
    )
    run.add_argument("--dry-run", action="store_true", help="list the runs without running them")
    run.set_defaults(func=cmd_run)

    reproduce = sub.add_parser(
        "reproduce", help="replay recorded runs and check the outcomes match"
    )
    reproduce.add_argument("results", help="a results folder with runs.jsonl and runs/")
    reproduce.add_argument("--out", help="where to write the replay (default <results>-replay)")
    reproduce.set_defaults(func=cmd_reproduce)

    replay_as = sub.add_parser(
        "replay-as", help="replay one strategy's recorded runs under another, with no model"
    )
    replay_as.add_argument("results", help="a results folder with runs.jsonl and runs/")
    replay_as.add_argument("--strategy", required=True, help="the recorded strategy, e.g. S7")
    replay_as.add_argument("--as", dest="to", required=True, help="the new one, e.g. S8")
    replay_as.add_argument("--out", required=True, help="results folder for both")
    replay_as.set_defaults(func=cmd_replay_as)

    report = sub.add_parser("report", help="build summary.md, CSV and the figure")
    report.add_argument("results")
    report.set_defaults(func=cmd_report)

    demo = sub.add_parser("demo", help="the same failure with and without the guard, as timelines")
    demo.add_argument("--task", default="refund-then-email")
    demo.add_argument("--fault", default="F2")
    demo.add_argument("--strategies", nargs="+", default=["S2", "S5"])
    demo.set_defaults(func=cmd_demo)

    show = sub.add_parser("show", help="print the timeline of one recorded run")
    show.add_argument("run", help="a runs/<run_id> folder or its events.jsonl.gz")
    show.set_defaults(func=cmd_show)

    inspector = sub.add_parser("inspector", help="build the HTML run inspector")
    inspector.add_argument("results", nargs="?", help="a results folder (default: scripted grid)")
    inspector.add_argument("--out", default="site/index.html")
    inspector.add_argument("--strategies", nargs="+", default=["S2", "S5"])
    inspector.set_defaults(func=cmd_inspector)

    tasks = sub.add_parser("tasks", help="list the tasks")
    tasks.add_argument("--held-out", action="store_true")
    tasks.set_defaults(func=cmd_tasks)

    check = sub.add_parser("check-ollama", help="try one task on a local model")
    check.add_argument("model", nargs="?", default="qwen2.5:7b")
    check.add_argument("--task", default="refund-single")
    check.add_argument("--fault", default="F2")
    check.add_argument("--strategy", default="S5")
    check.add_argument("--num-ctx", type=int, default=8192)
    check.set_defaults(func=cmd_check_ollama)

    unresolved = sub.add_parser("unresolved", help="list the actions that wait for a person")
    unresolved.add_argument("--journal", default="nottwice.db")
    unresolved.set_defaults(func=cmd_unresolved)

    resolve = sub.add_parser("resolve", help="record what a person found out about an action")
    resolve.add_argument("action_id", help="as listed by `nottwice unresolved`")
    answer = resolve.add_mutually_exclusive_group(required=True)
    answer.add_argument("--done", action="store_true", help="it happened")
    answer.add_argument("--not-done", dest="done", action="store_false", help="it did not")
    resolve.add_argument("--journal", default="nottwice.db")
    resolve.set_defaults(func=cmd_resolve)

    prune = sub.add_parser(
        "prune",
        help="delete done or failed actions not changed for some days",
        description="Delete the actions that are done or failed and have not changed for "
        "--older-than days, with their records. Unfinished actions, and those waiting for a "
        "person, are always kept. A deleted action is forgotten: an agent asking for it again "
        "counts as a new request, so choose a time longer than any task runs or retries.",
    )
    prune.add_argument("--older-than", type=_days, required=True, metavar="DAYS")
    prune.add_argument("--dry-run", action="store_true", help="only count them")
    prune.add_argument("--journal", default="nottwice.db")
    prune.set_defaults(func=cmd_prune)

    shop = sub.add_parser("mcp-shop", help="serve one task's shop as an MCP server (needs [mcp])")
    shop.add_argument("--task", default="refund-then-email")
    shop.add_argument(
        "--lose-first-reply",
        default="refund",
        help="tool whose first call acts but reports a timeout ('none' to turn off)",
    )
    shop.add_argument("--http", metavar="HOST:PORT", help="serve over Streamable HTTP")
    shop.set_defaults(func=cmd_mcp_shop)

    proxy = sub.add_parser(
        "mcp-proxy", help="put the guard in front of an MCP server (needs [mcp])"
    )
    proxy.add_argument("--contracts", required=True, help="TOML file of tool contracts")
    suggest = sub.add_parser(
        "suggest-contracts", help="draft contracts from an MCP server's tools (needs [mcp])"
    )
    suggest.add_argument("--out", help="write the draft here instead of printing it")
    _server_arguments(suggest)
    suggest.add_argument(
        "command", nargs=argparse.REMAINDER, help="-- <command that starts the server>, if no --url"
    )
    suggest.set_defaults(func=cmd_suggest_contracts)
    proxy.add_argument("--journal", default="nottwice.db")
    _server_arguments(proxy)
    proxy.add_argument(
        "--listen", metavar="HOST:PORT", help="serve clients over Streamable HTTP, not stdio"
    )
    proxy.add_argument(
        "--listen-token-env",
        metavar="NAME",
        help="environment variable holding the token every --listen request must carry",
    )
    proxy.add_argument(
        "--task",
        help="the one task this proxy serves: a restart then does not repeat what it already did",
    )
    proxy.add_argument(
        "--call-timeout",
        type=_seconds,
        default=30.0,
        metavar="SECONDS",
        help="how long to wait for the server's answer to a guarded call before its outcome "
        "counts as unknown (30). Keep it below your client's own timeout, so the client gets "
        "the guard's answer instead of giving up and sending the call again",
    )
    proxy.add_argument(
        "--log",
        choices=["warning", "info", "debug"],
        help="write what the guard decides and does to stderr, from this level up",
    )
    proxy.add_argument(
        "--alert-url",
        metavar="URL",
        help="post each action that starts to wait for a person here, as JSON with a 'text' "
        "field (a Slack-style webhook); ${VAR} reads an environment variable",
    )
    proxy.add_argument(
        "--alert-header",
        action="append",
        default=[],
        metavar="'NAME: VALUE'",
        help="a header to send with each alert; ${VAR} reads an environment variable",
    )
    proxy.add_argument(
        "command", nargs=argparse.REMAINDER, help="-- <command that starts the server>, if no --url"
    )
    proxy.set_defaults(func=cmd_mcp_proxy)
    return parser


def _server_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--url", help="the server's Streamable HTTP endpoint, instead of a command")
    parser.add_argument(
        "--header",
        action="append",
        default=[],
        help="'Name: value' to send to the --url server; ${VAR} reads an environment variable",
    )


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
