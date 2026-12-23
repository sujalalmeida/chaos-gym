from dataclasses import replace

import pytest

from chaosgym.comparison import EffectChange, compare_runs
from chaosgym.refund.experiment import run_refund_experiment
from chaosgym.results import RunStatus


def test_compare_refunds():
    unsafe = run_refund_experiment("unsafe")
    protected = run_refund_experiment("protected")
    diff = compare_runs(unsafe, protected)
    assert diff.before.attempts == diff.after.attempts == 2
    assert diff.before.activations == diff.after.activations == 1
    assert diff.before.status == RunStatus.FAILED
    assert diff.after.status == RunStatus.PASSED
    assert EffectChange("refund", unsafe.order_id, 2, 1) in diff.effects
    assert EffectChange("email", unsafe.order_id, 1, 1) in diff.effects


def test_compare_distinguishes_resources_and_untriggered_runs():
    run = run_refund_experiment("protected")
    other = replace(
        run,
        effects=(replace(run.effects[0], resource_id="other"),),
        status=RunStatus.NOT_TRIGGERED,
        fault=replace(run.fault, triggered=False, activation_count=0),
    )
    diff = compare_runs(run, other)
    assert EffectChange("refund", "other", 0, 1) in diff.effects
    assert EffectChange("refund", run.order_id, 1, 0) in diff.effects
    assert diff.after.status == RunStatus.NOT_TRIGGERED
    assert not diff.after.triggered
    with pytest.raises(ValueError):
        compare_runs(run, replace(run, fault=replace(run.fault, on_call=2)))


def test_compare_cli(tmp_path):
    import json

    from typer.testing import CliRunner

    from chaosgym.cli import app
    from chaosgym.reporting import write_report

    args = ["compare"]
    for variant in ("unsafe", "protected"):
        run = run_refund_experiment(variant)
        write_report(run, tmp_path)
        args.append(run.run_id)
    args.extend(["--root", str(tmp_path)])
    runner = CliRunner()
    assert "-1" in runner.invoke(app, args).output
    result = runner.invoke(app, args + ["--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["before"]["status"] == "failed"
    args[1] = "invalid"
    assert runner.invoke(app, args).exit_code == 2
