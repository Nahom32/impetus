"""The evaluation suite's results, scenario by scenario."""

from datetime import timedelta

import pytest

from impetus.eval.baseline import QueueBaseline
from impetus.eval.metrics import Metrics, measure
from impetus.eval.scenario import Scenario
from impetus.eval.scenarios import SINGLE, SUITE, THREE_AGREEING, WORKED_EXAMPLE
from impetus.eval.simulate import simulate
from impetus.eval.systems import ImpetusSystem


def both(scenario: Scenario) -> tuple[Metrics, Metrics]:
    return measure(simulate(scenario, ImpetusSystem)), measure(simulate(scenario, QueueBaseline))


@pytest.mark.parametrize("scenario", SUITE, ids=lambda s: s.name)
def test_impetus_delivers_validly_within_budget(scenario: Scenario) -> None:
    m = measure(simulate(scenario, ImpetusSystem))
    assert m.valid, m.delivery
    assert m.over_budget == {}
    assert m.unnecessary == 0
    assert m.duplicates_after_restart == 0


@pytest.mark.parametrize("scenario", [SINGLE, THREE_AGREEING], ids=lambda s: s.name)
def test_straightforward_tasks_show_the_overhead(scenario: Scenario) -> None:
    impetus, queue = both(scenario)
    assert scenario.straightforward
    assert (impetus.delivery, queue.delivery) == ("delivered", "delivered")
    assert impetus.calls == queue.calls
    assert impetus.used == queue.used
    assert impetus.decisions > 0 == queue.decisions  # the price: a recorded decision per event


def test_a_single_run_takes_as_long_either_way() -> None:
    impetus, queue = both(SINGLE)
    assert impetus.makespan == queue.makespan == timedelta(minutes=90)


def test_independent_runs_overlap_under_impetus() -> None:
    impetus, queue = both(THREE_AGREEING)
    assert impetus.makespan == timedelta(hours=4, minutes=30)
    assert queue.makespan == timedelta(hours=7)


def test_the_worked_example() -> None:
    impetus, queue = both(WORKED_EXAMPLE)
    assert impetus.delivery == "partial, gaps stated"
    assert impetus.used == {"gpu_hours": 9}
    assert queue.delivery == "delivered, over budget"
    assert queue.over_budget == {"gpu_hours": 2}
    assert queue.unnecessary == 1  # it ran explainer D
