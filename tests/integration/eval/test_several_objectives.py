"""A run can hold several objectives, each delivered and judged on its own."""

from datetime import datetime, timedelta
from typing import Any

from impetus.arbiter.selection import Selection
from impetus.core.ids import ObjectiveId
from impetus.eval.metrics import measure
from impetus.eval.scenario import START, Input, Scenario
from impetus.eval.scenarios import OBJECTIVE, RECHECK, cluster, config, request, runs
from impetus.eval.simulate import simulate
from impetus.eval.systems import on_shared_executor
from impetus.events.adapter import RawInput
from impetus.events.sources.user import UserRequest

SECOND = ObjectiveId("obj_second")


def two_objectives() -> dict[str, Any]:
    settings = dict(config("A"))
    [first] = settings["objectives"]
    second = dict(first) | {"id": SECOND, "outcome": "compare explainers A again"}
    return settings | {"objectives": [first, second]}


def second_request(now: datetime) -> RawInput:
    return UserRequest(
        principal="alice", text="compare explainers A", objective_id=SECOND, message_id="request-2"
    )


TWO = Scenario(
    name="two objectives",
    description="Two objectives, each asking for a run of A, the second an hour later.",
    config=two_objectives(),
    script=cluster({"A": 60}),
    inputs=(request("A"), Input(timedelta(hours=1), second_request)),
    necessary=runs("A") | {RECHECK},
)


def test_the_scenario_lists_every_objective() -> None:
    assert TWO.objective_ids == (ObjectiveId(OBJECTIVE), SECOND)


def test_each_objective_is_delivered_and_judged() -> None:
    run = simulate(TWO, on_shared_executor("impetus", Selection()))
    assert set(run.deliveries) == {ObjectiveId(OBJECTIVE), SECOND}
    assert all(d.kind == "delivered" for d in run.deliveries.values())
    first_at, second_at = (run.deliveries[o].at for o in TWO.objective_ids)
    assert first_at is not None
    assert second_at is not None
    assert second_at > first_at  # the run waited for the later objective

    # every job is attributed to the objective whose goal it served
    served = {run.owners[e.goal_id] for e in run.executions}
    assert served == {ObjectiveId(OBJECTIVE), SECOND}

    metrics = measure(run)
    assert metrics.valid
    assert metrics.objectives == {
        OBJECTIVE: ("delivered", True),
        SECOND: ("delivered", True),
    }
    assert metrics.makespan == second_at - START
