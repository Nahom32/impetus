from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta

from impetus.core.budget import Usage
from impetus.core.ids import AttemptId, GoalId, ObjectiveId
from impetus.eval.cluster import Execution
from impetus.eval.metrics import measure
from impetus.eval.scenario import START, Scenario
from impetus.eval.simulate import Restart, Run
from impetus.eval.systems import Activity, Delivery
from impetus.execution.simulated import JobSpec

SCENARIO = Scenario(
    name="s",
    description="",
    config={},
    script=lambda outcome: JobSpec(),
    inputs=(),
    necessary=frozenset({"run A", "run B"}),
)


def execution(outcome: str, minutes: int, attempt: str, gpu: float = 3) -> Execution:
    return Execution(
        AttemptId(attempt),
        GoalId("g"),
        outcome,
        START + timedelta(minutes=minutes),
        Usage(gpu_hours=gpu),
    )


def run(
    delivery: Delivery,
    *executions: Execution,
    restarts: tuple[Restart, ...] = (),
    applied: Sequence[tuple[datetime, AttemptId]] = (),
) -> Run:
    return Run(
        scenario=SCENARIO,
        system="x",
        delivery=delivery,
        executions=executions,
        activity=Activity(applied=list(applied), decisions=7),
        restarts=restarts,
        limit={"gpu_hours": 10},
        finished_at=START + timedelta(hours=5),
        wall_seconds=0.002,
    )


def test_a_clean_valid_delivery() -> None:
    m = measure(
        run(
            Delivery("delivered", START + timedelta(hours=2), checks_pass=True),
            execution("run A", 0, "a/1"),
            execution("run B", 10, "b/1"),
        )
    )
    assert (m.delivery, m.valid, m.calls, m.unnecessary) == ("delivered", True, 2, 0)
    assert m.used == {"gpu_hours": 6}
    assert m.over_budget == {}
    assert m.makespan == timedelta(hours=2)
    assert (m.decisions, m.wall_ms) == (7, 2.0)


def test_verdicts() -> None:
    a = execution("run A", 0, "a/1")
    assert measure(run(Delivery("none"), a)).delivery == "not delivered"
    assert measure(run(Delivery("delivered"), a)).delivery == "delivered, checks fail"
    assert measure(run(Delivery("partial", unresolved=("rerun B",)), a)).valid
    assert not measure(run(Delivery("partial"), a)).valid
    expensive = measure(
        run(Delivery("delivered", checks_pass=True), a, execution("run B", 1, "b/1", gpu=8))
    )
    assert (expensive.delivery, expensive.valid) == ("delivered, over budget", False)
    assert expensive.over_budget == {"gpu_hours": 1}


def test_unnecessary_calls_count_duplicates_and_unneeded_work() -> None:
    m = measure(
        run(
            Delivery("delivered", checks_pass=True),
            execution("run A", 0, "a/1"),
            execution("run A", 40, "a/2"),
            execution("add explainer D", 50, "d/1"),
        )
    )
    assert (m.calls, m.unnecessary) == (3, 2)


def test_restarts_measure_duplicates_and_time_to_resume() -> None:
    restart = Restart(START + timedelta(minutes=30), START + timedelta(minutes=40))
    m = measure(
        run(
            Delivery("delivered", checks_pass=True),
            execution("run A", 0, "a/1"),
            execution("run A", 40, "a/2"),
            execution("run B", 45, "b/1"),
            restarts=(restart,),
            applied=[(START + timedelta(minutes=100), AttemptId("a/2"))],
        )
    )
    assert m.duplicates_after_restart == 1
    assert m.time_to_resume == (timedelta(hours=1),)

    idle = measure(run(Delivery("delivered", checks_pass=True), restarts=(restart,)))
    assert idle.time_to_resume == (None,)


def test_several_objectives_are_each_judged_on_their_own_budget() -> None:
    first, second = ObjectiveId("first"), ObjectiveId("second")
    done = Delivery("delivered", START + timedelta(hours=2), checks_pass=True)
    later = Delivery("delivered", START + timedelta(hours=3), checks_pass=True)
    jobs = (
        Execution(AttemptId("a/1"), GoalId("ga"), "run A", START, Usage(gpu_hours=3)),
        Execution(AttemptId("b/1"), GoalId("gb"), "run B", START, Usage(gpu_hours=4)),
        Execution(AttemptId("b/2"), GoalId("gb"), "run B", START, Usage(gpu_hours=4)),
    )
    both = replace(
        run(done, *jobs),
        deliveries={first: done, second: later},
        limits={first: {"gpu_hours": 5}, second: {"gpu_hours": 5}},
        owners={GoalId("ga"): first, GoalId("gb"): second},
    )
    m = measure(both)
    # each budget is its own: the first objective spent 3 of 5, the second 8 of 5
    assert m.objectives == {
        "first": ("delivered", True),
        "second": ("delivered, over budget", False),
    }
    assert m.delivery == "first: delivered; second: delivered, over budget"
    assert not m.valid
    assert m.over_budget == {"second gpu_hours": 3}
    assert m.used == {"gpu_hours": 11}
    assert m.makespan == timedelta(hours=3)  # until the last objective was delivered

    within = replace(both, executions=jobs[:2])
    assert measure(within).valid


def test_one_objective_keeps_the_plain_verdict() -> None:
    done = Delivery("delivered", START + timedelta(hours=2), checks_pass=True)
    single = replace(run(done, execution("run A", 0, "a/1")), deliveries={ObjectiveId("o"): done})
    m = measure(single)
    assert (m.delivery, m.objectives) == ("delivered", {})
