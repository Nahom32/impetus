"""The scripted cluster records what each job actually cost."""

from datetime import timedelta

from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import GoalId, attempt_id
from impetus.core.lifecycle import GoalState
from impetus.eval.cluster import Cluster
from impetus.eval.scenario import START
from impetus.execution.simulated import JobSpec
from tests.factories import goal, held

G = GoalId("g")


def test_paused_and_resumed_work_is_charged_what_it_used() -> None:
    clock = ManualClock(START)
    cluster = Cluster(
        clock,
        lambda outcome: JobSpec(latency=timedelta(hours=4), usage=Usage(credits=4)),
        resume_latency=timedelta(minutes=15),
        resume_usage=Usage(credits=0.1),
    )
    work = goal("g", GoalState.ACTIVE, allowance=held(G), target_outcome="implement")
    first, second = attempt_id(G, 1), attempt_id(G, 2)
    cluster.executor.dispatch(work, held(G), first)
    clock.advance(timedelta(hours=1))
    cluster.executor.cancel(first, "paused")
    cluster.executor.dispatch(work, held(G), second)
    paused, resumed = cluster.executions
    assert (paused.attempt_id, paused.usage) == (first, Usage(credits=1))
    assert (resumed.attempt_id, resumed.usage) == (second, Usage(credits=3.1))
    assert cluster.used == Usage(credits=4.1)  # the work once, plus one re-ramp
    assert [e.outcome for e in cluster.executions] == ["implement", "implement"]
