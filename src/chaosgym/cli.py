"""Command-line entry point for local reliability experiments."""

import json
from dataclasses import asdict
from enum import StrEnum
from importlib.resources import files
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from chaosgym.comparison import compare_runs
from chaosgym.core.models import RunResult
from chaosgym.core.supervisor import run_scenario
from chaosgym.history import HistoryError, HistoryStore, RebuildResult
from chaosgym.refund.agent import AgentVariant
from chaosgym.refund.experiment import run_refund_experiment
from chaosgym.reporting import write_report
from chaosgym.results import RunStatus
from chaosgym.scenarios import load_scenario

app = typer.Typer(no_args_is_help=True, add_completion=False)
demo = typer.Typer(no_args_is_help=True)
app.add_typer(demo, name="demo", help="Run deterministic sandbox examples.")


class DemoVariant(StrEnum):
    BOTH = "both"
    UNSAFE = "unsafe"
    PROTECTED = "protected"


EXIT_CODES = {
    RunStatus.PASSED: 0,
    RunStatus.FAILED: 1,
    RunStatus.TEST_ERROR: 2,
    RunStatus.NOT_TRIGGERED: 3,
    RunStatus.INCONCLUSIVE: 4,
}


def _show_run(console: Console, run: RunResult, path: Path, show_trace: bool) -> None:
    console.print(f"{run.variant or run.scenario}: {run.status.value.upper()}")
    console.print(
        f"  Fault triggered: {run.fault.triggered} | Target attempts: {run.fault.attempts}"
    )
    checks = Table("Assertion", "Expected", "Actual", "Status")
    for check in run.assertions:
        checks.add_row(check.name, str(check.expected), str(check.actual), check.status.value)
    console.print(checks)
    if show_trace:
        for event in run.events:
            console.print(
                f"  {event.event_id} +{event.elapsed_ms}ms {event.event_type} {event.operation}",
                soft_wrap=True,
            )
            if event.attempt is not None or event.effect_id:
                console.print(
                    f"    attempt={event.attempt} effect={event.effect_id}", soft_wrap=True
                )
    if run.application_error:
        console.print(f"  Application error: {run.application_error}")
    if run.test_error:
        console.print(f"  Test error: {run.test_error}", soft_wrap=True)
    if run.limit_violation:
        console.print(f"  Limit exceeded: {run.limit_violation}")
    console.print(f"  Total tool calls: {run.tool_calls}")
    console.print(f"  Fault event: {run.fault.event_id or 'none'}")
    console.print(f"  Report: {path}", soft_wrap=True)


@demo.command("refund")
def refund_demo(
    variant: Annotated[DemoVariant, typer.Option(help="Agent variant to run.")] = DemoVariant.BOTH,
    output: Annotated[Path, typer.Option(help="Local run artifact directory.")] = Path(
        ".chaosgym/runs"
    ),
    on_call: Annotated[int, typer.Option(min=1, help="Refund call to fault.")] = 1,
    max_attempts: Annotated[int, typer.Option(min=1, help="Maximum refund attempts.")] = 2,
    order_id: Annotated[str, typer.Option(help="Sandbox order identifier.")] = "ORD-1042",
    trace: Annotated[bool, typer.Option(help="Print the event timeline.")] = False,
    json_output: Annotated[
        bool, typer.Option("--json", help="Print JSON instead of tables.")
    ] = False,
) -> None:
    """Compare unsafe and protected refunds under the same lost acknowledgment."""
    variants = list(AgentVariant) if variant == DemoVariant.BOTH else [AgentVariant(variant.value)]
    runs = []
    artifacts = []
    try:
        for selected in variants:
            run = run_refund_experiment(
                selected, on_call=on_call, max_attempts=max_attempts, order_id=order_id
            )
            path = write_report(run, output)
            runs.append(run)
            artifacts.append(path)
    except (OSError, ValueError) as error:
        Console(stderr=True, markup=False).print(f"Test error: {error}")
        raise typer.Exit(2) from error

    if json_output:
        typer.echo(
            json.dumps(
                [
                    dict(asdict(run), report_path=str(path))
                    for run, path in zip(runs, artifacts, strict=True)
                ],
                indent=2,
            )
        )
    else:
        console = Console(markup=False)
        for run, path in zip(runs, artifacts, strict=True):
            _show_run(console, run, path, trace)

    if variant != DemoVariant.BOTH:
        raise typer.Exit(EXIT_CODES[runs[0].status])
    if (
        runs[0].status == RunStatus.FAILED
        and runs[0].assertions[0].actual == 2
        and runs[1].status == RunStatus.PASSED
    ):
        raise typer.Exit(0)
    for status in (RunStatus.TEST_ERROR, RunStatus.NOT_TRIGGERED, RunStatus.INCONCLUSIVE):
        if any(run.status == status for run in runs):
            raise typer.Exit(EXIT_CODES[status])
    raise typer.Exit(1)


@app.command("init")
def initialize(
    path: Annotated[Path, typer.Option(help="Scenario file to create.")] = Path("chaosgym.yaml"),
) -> None:
    """Create a runnable local refund scenario without overwriting existing files."""
    template = files("chaosgym").joinpath("templates/refund.yaml").read_text(encoding="utf-8")
    try:
        with path.open("x", encoding="utf-8") as stream:
            stream.write(template)
    except OSError as error:
        Console(stderr=True, markup=False).print(f"Cannot create scenario: {error}")
        raise typer.Exit(2) from error
    typer.echo(f"Created {path}")


@app.command("test")
def test_scenario(
    path: Annotated[Path, typer.Argument(help="Trusted local YAML scenario.")],
    output: Annotated[Path, typer.Option(help="Run artifact directory.")] = Path(".chaosgym/runs"),
    trace: Annotated[bool, typer.Option(help="Print the event timeline.")] = False,
    json_output: Annotated[bool, typer.Option("--json", help="Print a JSON result.")] = False,
) -> None:
    """Run a configured Python application with faults, assertions, and limits."""
    try:
        spec = load_scenario(path)
        run = run_scenario(spec, module_root=path.resolve().parent)
        report = write_report(run, output)
    except (OSError, ValueError) as error:
        Console(stderr=True, markup=False).print(f"Test error: {error}")
        raise typer.Exit(2) from error
    if json_output:
        typer.echo(json.dumps(dict(asdict(run), report_path=str(report)), indent=2))
    else:
        _show_run(Console(markup=False), run, report, trace)
    raise typer.Exit(EXIT_CODES[run.status])


def _prepare_history(store: HistoryStore, *, rebuild: bool = False) -> RebuildResult | None:
    if store.root.exists() and not store.root.is_dir():
        raise HistoryError("History root must be a directory")
    has_unindexed_reports = not store.database.exists() and any(
        store.root.glob("run-*/report.json")
    )
    if rebuild or has_unindexed_reports:
        result = store.rebuild()
        if result.skipped:
            Console(stderr=True, markup=False).print(
                f"Skipped {len(result.skipped)} invalid report(s). "
                "Use history --rebuild --json for diagnostics."
            )
        return result
    return None


@app.command("history")
def history(
    root: Annotated[Path, typer.Option(help="Saved run directory.")] = Path(".chaosgym/runs"),
    status: Annotated[RunStatus | None, typer.Option(help="Filter by run outcome.")] = None,
    project: Annotated[str | None, typer.Option(help="Filter by exact project name.")] = None,
    scenario: Annotated[str | None, typer.Option()] = None,
    fault_type: Annotated[str | None, typer.Option("--fault")] = None,
    limit: Annotated[int, typer.Option(min=1, max=1000, help="Maximum runs to list.")] = 20,
    offset: Annotated[int, typer.Option(min=0, help="Skip this many runs.")] = 0,
    rebuild: Annotated[bool, typer.Option(help="Rebuild SQLite summaries from reports.")] = False,
    json_output: Annotated[
        bool, typer.Option("--json", help="Print history and rebuild diagnostics.")
    ] = False,
) -> None:
    """List saved runs, most recent first."""
    try:
        store = HistoryStore(root)
        rebuilt = _prepare_history(store, rebuild=rebuild)
        rows = store.list_runs(
            status=status,
            project=project,
            scenario=scenario,
            fault_type=fault_type,
            limit=limit,
            offset=offset,
        )
    except (OSError, ValueError) as error:
        Console(stderr=True, markup=False).print(f"History error: {error}")
        raise typer.Exit(2) from error
    if json_output:
        typer.echo(
            json.dumps(
                {
                    "runs": [asdict(row) for row in rows],
                    "limit": limit,
                    "offset": offset,
                    "rebuild": asdict(rebuilt) if rebuilt is not None else None,
                },
                indent=2,
            )
        )
        return
    console = Console(markup=False)
    if rebuilt is not None:
        console.print(f"Indexed {rebuilt.indexed} report(s); skipped {len(rebuilt.skipped)}.")
    if not rows:
        console.print("No saved runs match.")
    for row in rows:
        console.print(f"{row.run_id}  {row.status.value.upper()}  {row.scenario}", soft_wrap=True)
        console.print(
            f"  {row.created_at}  project={row.project or '-'}  variant={row.variant or '-'}",
            soft_wrap=True,
        )


@app.command("show")
def show(
    run_id: Annotated[str, typer.Argument(help="Full run identifier, or latest.")],
    root: Annotated[Path, typer.Option(help="Saved run directory.")] = Path(".chaosgym/runs"),
    trace: Annotated[bool, typer.Option(help="Print the stored event timeline.")] = False,
    json_output: Annotated[
        bool, typer.Option("--json", help="Print the stored JSON result.")
    ] = False,
) -> None:
    """Inspect saved assertions and evidence without rerunning an application."""
    try:
        store = HistoryStore(root)
        if run_id == "latest":
            _prepare_history(store)
            rows = store.list_runs(limit=1)
            if not rows:
                raise HistoryError("No saved runs are available")
            run_id = rows[0].run_id
        run = store.load(run_id)
        path = root / run.run_id / "report.json"
    except (OSError, ValueError) as error:
        Console(stderr=True, markup=False).print(f"Cannot inspect run: {error}")
        raise typer.Exit(2) from error
    if json_output:
        typer.echo(json.dumps(dict(asdict(run), report_path=str(path)), indent=2))
    else:
        _show_run(Console(markup=False), run, path, trace)


@app.command()
def serve(
    root: Annotated[Path, typer.Option(help="Saved run directory.")] = Path(".chaosgym/runs"),
    port: Annotated[int, typer.Option(min=1, max=65535)] = 8765,
) -> None:
    """Serve saved runs on 127.0.0.1."""
    try:
        import uvicorn

        from chaosgym.api import create_app
    except ImportError as error:
        typer.echo("Install the API extra with pip install 'chaosgym[api]'.", err=True)
        raise typer.Exit(2) from error
    try:
        _prepare_history(HistoryStore(root))
    except (OSError, ValueError) as error:
        typer.echo(f"History error: {error}", err=True)
        raise typer.Exit(2) from error
    uvicorn.run(
        create_app(root), host="127.0.0.1", port=port, proxy_headers=False, access_log=False
    )


@app.command()
def compare(
    before: str,
    after: str,
    root: Annotated[Path, typer.Option(help="Saved run directory.")] = Path(".chaosgym/runs"),
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Compare two saved runs by full identifier."""
    store = HistoryStore(root)
    try:
        diff = compare_runs(store.load(before), store.load(after))
    except (OSError, ValueError) as error:
        typer.echo(f"Cannot compare runs: {error}", err=True)
        raise typer.Exit(2) from error
    if json_output:
        typer.echo(json.dumps(asdict(diff), indent=2))
        return
    console = Console(markup=False)
    console.print(diff.scenario)
    for label, row in (("Before", diff.before), ("After", diff.after)):
        console.print(
            f"{label} {row.run_id}  {row.variant or '-'}  {row.status.value}", soft_wrap=True
        )
        console.print(f"  Attempts: {row.attempts}  Activations: {row.activations}")
    table = Table("Effect", "Resource", "Before", "After", "Change")
    for item in diff.effects:
        table.add_row(
            item.kind,
            item.resource_id,
            str(item.before),
            str(item.after),
            f"{item.after - item.before:+d}",
        )
    console.print(table)
