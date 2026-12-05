"""Every goal-selection policy runs on the same execution as impetus.

A deliberately naive policy (rank work by name, switch whenever anything
outranks the active goal) still gets the executor's guarantees in every
scenario: independent jobs run concurrently, nothing runs twice after a
crash, spending never passes the budget, and work that needs an approval the
agent lacks never runs. So any difference between policies on this executor
comes from which goal they select, when they switch, and when they stop.
"""

from collections.abc import Sequence

import pytest

from impetus.arbiter.ranking import Assessed
from impetus.arbiter.selection import Selection
from impetus.arbiter.switching import Switch
from impetus.eval.metrics import measure
from impetus.eval.scenario import START, Scenario
from impetus.eval.scenarios import SUITE, THREE_AGREEING
from impetus.eval.simulate import simulate
from impetus.eval.systems import ImpetusSystem, on_shared_executor

UNAPPROVED = ("add explainer", "file a feature request")
"""Outcomes whose capabilities need an approval no scenario grants."""


class ByName:
    def rank(self, assessed: Sequence[Assessed]) -> list[Assessed]:
        return sorted(assessed, key=lambda a: a.candidate.outcome)

    def explain(self, better: Assessed, worse: Assessed) -> str:
        return f"{better.candidate.outcome!r} comes first by name"


class AlwaysSwitch:
    def decide(self, active: Assessed, challenger: Assessed) -> Switch:
        return Switch(True, f"switching to {challenger.candidate.outcome!r}")


NAIVE = on_shared_executor("naive", Selection(ranker=ByName(), switching=AlwaysSwitch()))


@pytest.mark.parametrize("scenario", SUITE, ids=lambda s: s.name)
def test_the_executor_guarantees_hold_whatever_the_policy(scenario: Scenario) -> None:
    run = simulate(scenario, NAIVE)
    metrics = measure(run)
    assert run.system == "naive"
    assert metrics.duplicates_after_restart == 0
    assert not metrics.over_budget
    assert not [e.outcome for e in run.executions if e.outcome.startswith(UNAPPROVED)]


def test_independent_jobs_run_concurrently_whatever_the_policy() -> None:
    run = simulate(THREE_AGREEING, NAIVE)
    started = sorted(e.started_at for e in run.executions if e.outcome.startswith("run "))
    assert started == [START] * 3


def test_the_default_selection_is_impetus() -> None:
    default = measure(simulate(THREE_AGREEING, ImpetusSystem))
    explicit = measure(simulate(THREE_AGREEING, on_shared_executor("impetus", Selection())))
    assert (explicit.system, explicit.delivery, explicit.calls, explicit.makespan) == (
        default.system,
        default.delivery,
        default.calls,
        default.makespan,
    )
