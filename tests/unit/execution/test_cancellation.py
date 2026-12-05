from datetime import timedelta

from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import AttemptId, GoalId, attempt_id
from impetus.core.lifecycle import GoalState
from impetus.core.records import OutcomeStatus
from impetus.execution.executor import Cancellable, JobStatus
from impetus.execution.host import HostExecutor, StubHost
from impetus.execution.simulated import JobSpec, SimulatedExecutor
from tests.factories import goal, held

G = GoalId("g")
AID = attempt_id(G, 1)


def running(clock: ManualClock) -> SimulatedExecutor:
    executor = SimulatedExecutor(
        clock, JobSpec(latency=timedelta(hours=4), usage=Usage(gpu_hours=4))
    )
    executor.dispatch(goal("g", GoalState.ACTIVE, allowance=held(G)), held(G), AID)
    executor.reports()  # the acknowledgement
    return executor


def test_a_running_simulated_job_stops_and_reports_what_it_used(clock: ManualClock) -> None:
    executor = running(clock)
    assert isinstance(executor, Cancellable)
    clock.advance(timedelta(hours=1))
    assert executor.cancel(AID, "goal closed")
    [final] = executor.reports()
    assert final.outcome.status is OutcomeStatus.CANCELLED
    assert final.outcome.usage == Usage(gpu_hours=1)  # a quarter of the way through
    assert final.report_id.endswith("/cancelled")
    record = executor.job(AID)
    assert record is not None
    assert record.status is JobStatus.CANCELLED
    clock.advance(timedelta(hours=5))
    assert executor.reports() == []  # the original result never arrives
    assert executor.cancelled == [AID]


def test_cancelling_is_idempotent_and_too_late_changes_nothing(clock: ManualClock) -> None:
    executor = running(clock)
    assert executor.cancel(AID, "x")
    assert not executor.cancel(AID, "again")
    assert executor.cancelled == [AID]
    assert not executor.cancel(AttemptId("unknown/attempt-1"), "x")

    done = running(ManualClock(clock.now()))
    done_clock = done._clock
    assert isinstance(done_clock, ManualClock)
    done_clock.advance(timedelta(hours=5))
    assert not done.cancel(AID, "too late")
    record = done.job(AID)
    assert record is not None
    assert record.status is JobStatus.SUCCEEDED


def test_hosts_without_cancel_are_reported_as_not_cancellable(clock: ManualClock) -> None:
    class Plain:
        def submit(self, brief: object) -> object: ...
        def lookup(self, attempt_id: object) -> None: ...
        def updates(self) -> list[object]:
            return []

    assert HostExecutor(StubHost(clock)).cancellable
    plain = HostExecutor(Plain())  # type: ignore[arg-type]
    assert not plain.cancellable
    assert not plain.cancel(AID, "x")


def test_a_stopped_goal_continues_from_where_it_stopped(clock: ManualClock) -> None:
    executor = running(clock)  # 4 hours of work, 4 GPU hours
    clock.advance(timedelta(hours=1))
    executor.cancel(AID, "paused")
    [stopped] = executor.reports()
    [progress] = stopped.outcome.evidence
    assert progress.data == {"progress": 0.25}
    assert progress.claim == "stopped with 25% of the work done"

    second = attempt_id(G, 2)
    executor.dispatch(goal("g", GoalState.ACTIVE, allowance=held(G)), held(G), second)
    executor.reports()
    clock.advance(timedelta(hours=2))
    executor.cancel(second, "paused again")
    [again] = executor.reports()
    assert again.outcome.usage == Usage(gpu_hours=2)  # two of the remaining three hours
    assert again.outcome.evidence[0].data == {"progress": 0.75}

    third = attempt_id(G, 3)
    executor.dispatch(goal("g", GoalState.ACTIVE, allowance=held(G)), held(G), third)
    executor.reports()
    clock.advance(timedelta(minutes=59))
    assert [r for r in executor.reports() if r.outcome.is_final] == []
    clock.advance(timedelta(minutes=1))
    [done] = [r for r in executor.reports() if r.outcome.is_final]
    assert done.outcome.status is OutcomeStatus.SUCCEEDED
    assert done.outcome.usage == Usage(gpu_hours=1)  # only the last quarter

    fresh = attempt_id(G, 4)
    executor.dispatch(goal("g", GoalState.ACTIVE, allowance=held(G)), held(G), fresh)
    record = executor.job(fresh)
    assert record is not None
    clock.advance(timedelta(hours=3, minutes=59))
    assert [r for r in executor.reports() if r.outcome.is_final] == []  # a full run again
