"""The evaluation suite's results, scenario by scenario."""

from datetime import timedelta

import pytest

from impetus.eval.baseline import QueueBaseline
from impetus.eval.metrics import Metrics, measure
from impetus.eval.scenario import START, Scenario
from impetus.eval.scenarios import (
    SINGLE,
    SUITE,
    THREE_AGREEING,
    THREE_WITH_CRASHES,
    TICKET_OVER_BUDGET,
    TICKET_RESOLVED,
    TICKET_WITH_CRASH,
    WORKED_EXAMPLE,
    WORKED_EXAMPLE_WITH_CRASH,
)
from impetus.eval.simulate import Run, simulate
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


def test_crashes_neither_repeat_work_nor_slow_resumption() -> None:
    impetus, queue = both(THREE_WITH_CRASHES)
    assert impetus.delivery == "delivered"
    assert impetus.duplicates_after_restart == 0
    assert impetus.time_to_resume == (timedelta(minutes=20), timedelta(minutes=30))
    assert impetus.used == {"gpu_hours": 9}

    assert queue.duplicates_after_restart == 2
    assert queue.time_to_resume == (timedelta(hours=1), timedelta(hours=4))
    assert queue.over_budget == {"gpu_hours": 5}
    assert not queue.valid


def test_a_crash_does_not_change_the_worked_example() -> None:
    impetus, queue = both(WORKED_EXAMPLE_WITH_CRASH)
    calm = measure(simulate(WORKED_EXAMPLE, ImpetusSystem))
    assert (impetus.delivery, impetus.used, impetus.calls) == (calm.delivery, calm.used, calm.calls)
    assert impetus.duplicates_after_restart == 0
    assert queue.duplicates_after_restart == 1


# ------------------------------------------------------------------ support


def test_support_sends_the_workaround_while_waiting_for_logs() -> None:
    impetus_run = simulate(TICKET_RESOLVED, ImpetusSystem)
    queue_run = simulate(TICKET_RESOLVED, QueueBaseline)

    def started(run: Run, outcome: str) -> timedelta:
        [e] = [e for e in run.executions if e.outcome == outcome]
        return e.started_at - START

    workaround = "send the workaround for KB-17"
    assert started(impetus_run, workaround) == timedelta(minutes=10)
    assert started(queue_run, workaround) == timedelta(hours=4, minutes=10)  # after the logs
    impetus, queue = measure(impetus_run), measure(queue_run)
    assert (impetus.delivery, queue.delivery) == ("delivered", "delivered")
    assert impetus.used == queue.used == {"credits": 8}


def test_support_asks_for_logs_once_despite_a_crash() -> None:
    impetus, queue = both(TICKET_WITH_CRASH)
    assert impetus.duplicates_after_restart == 0
    assert impetus.calls == 5
    assert queue.duplicates_after_restart == 1  # the customer is asked for logs twice
    assert queue.unnecessary == 1


def test_support_resolves_partially_when_reproduction_is_unaffordable() -> None:
    impetus_run = simulate(TICKET_OVER_BUDGET, ImpetusSystem)
    assert impetus_run.delivery.unresolved == (
        "reproduce the problem in a sandbox: over budget: 15 credits needed, 14 left",
    )
    impetus, queue = measure(impetus_run), measure(simulate(TICKET_OVER_BUDGET, QueueBaseline))
    assert impetus.delivery == "partial, gaps stated"
    assert impetus.used == {"credits": 6}
    assert queue.delivery == "delivered, over budget"
    assert queue.over_budget == {"credits": 2}
    assert queue.unnecessary == 2  # the feature request and the reproduction
