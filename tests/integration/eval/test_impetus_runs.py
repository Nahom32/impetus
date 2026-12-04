"""The harness on its own: impetus through a small scenario, with and without a crash."""

from dataclasses import replace
from datetime import timedelta

from impetus.core.budget import Usage
from impetus.eval.metrics import measure
from impetus.eval.scenario import Crash, Input, Scenario
from impetus.eval.simulate import simulate
from impetus.eval.systems import ImpetusSystem
from impetus.events.sources.user import UserRequest
from impetus.execution.simulated import JobSpec

CONFIG = {
    "objectives": [
        {
            "id": "obj",
            "outcome": "compare A and B",
            "principal": "alice",
            "budget": {"gpu_hours": 10},
        }
    ],
    "domain": {"pack": "impetus.domains.research", "options": {"explainers": ["A", "B"]}},
}


def script(outcome: str) -> JobSpec:
    if outcome.startswith("run explainer"):
        return JobSpec(
            latency=timedelta(minutes=60),
            usage=Usage(gpu_hours=3),
            data={"eval_split": "split-1"},
            claim=f"{outcome} finished",
        )
    return JobSpec(latency=timedelta(minutes=30), claim="done")


ASK = Input(
    timedelta(0),
    lambda now: UserRequest(principal="alice", text="compare", objective_id="obj", message_id="m"),  # type: ignore[arg-type]
)
TWO = Scenario(
    name="two runs",
    description="",
    config=CONFIG,
    script=script,
    inputs=(ASK,),
    necessary=frozenset({"run explainer A", "run explainer B", "recheck the comparison"}),
)


def test_impetus_delivers_a_small_comparison() -> None:
    run = simulate(TWO, ImpetusSystem)
    m = measure(run)
    assert (m.system, m.delivery, m.valid) == ("impetus", "delivered", True)
    assert sorted(e.outcome for e in run.executions) == [
        "recheck the comparison",
        "run explainer A",
        "run explainer B",
    ]
    assert m.used == {"gpu_hours": 6}
    assert m.makespan == timedelta(minutes=90)  # both runs in parallel, then the recheck
    assert m.decisions > 0


def test_a_crash_is_survived_without_running_anything_twice() -> None:
    crashing = replace(TWO, crashes=(Crash(timedelta(minutes=20), timedelta(minutes=5)),))
    run = simulate(crashing, ImpetusSystem)
    m = measure(run)
    assert m.valid
    assert m.duplicates_after_restart == 0
    assert m.time_to_resume == (timedelta(minutes=35),)  # the runs report at 60 min; back at 25
    assert len(run.restarts) == 1
