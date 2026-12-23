"""Side-by-side evidence from saved runs."""

from collections import Counter
from dataclasses import dataclass

from chaosgym.core.models import RunResult
from chaosgym.results import RunStatus


@dataclass(frozen=True)
class Outcome:
    run_id: str
    status: RunStatus
    variant: str | None
    attempts: int
    activations: int
    triggered: bool


@dataclass(frozen=True)
class EffectChange:
    kind: str
    resource_id: str
    before: int
    after: int


@dataclass(frozen=True)
class Comparison:
    scenario: str
    before: Outcome
    after: Outcome
    effects: tuple[EffectChange, ...]


def _outcome(run: RunResult) -> Outcome:
    fault = run.fault
    return Outcome(
        run.run_id, run.status, run.variant, fault.attempts, fault.activation_count, fault.triggered
    )


def _configuration(run: RunResult):
    fault = run.fault
    return (
        run.project,
        run.scenario,
        fault.type,
        fault.target,
        fault.on_call,
        fault.times,
        fault.delay_seconds,
    )


def compare_runs(before: RunResult, after: RunResult) -> Comparison:
    if _configuration(before) != _configuration(after):
        raise ValueError("Select runs with the same project, scenario and fault configuration")
    left, right = (Counter((e.kind, e.resource_id) for e in run.effects) for run in (before, after))
    effects = tuple(
        EffectChange(*key, left[key], right[key]) for key in sorted(left.keys() | right.keys())
    )
    return Comparison(before.scenario, _outcome(before), _outcome(after), effects)
