from collections.abc import Sequence
from datetime import timedelta

import pytest

from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import AttemptId, GoalId, JobId, attempt_id
from impetus.core.lifecycle import GoalState
from impetus.core.records import Goal, OutcomeStatus
from impetus.execution.executor import Executor, JobStatus, Report
from impetus.execution.simulated import JobSpec, SimulatedExecutor
from tests.factories import goal, held

COST = Usage(gpu_hours=2)


def running(name: str = "g") -> Goal:
    return goal(name, GoalState.ACTIVE, allowance=held(GoalId(name)), attempts=1)


def send(executor: SimulatedExecutor, name: str = "g") -> AttemptId:
    g = running(name)
    aid = attempt_id(g.id, 1)
    executor.dispatch(g, held(g.id), aid)
    return aid


def summary(reports: Sequence[Report]) -> list[tuple[str, int | None, str]]:
    return [(str(r.outcome.goal_id), r.sequence, r.outcome.status.value) for r in reports]


def status(executor: SimulatedExecutor, aid: AttemptId) -> JobStatus:
    record = executor.job(aid)
    assert record is not None
    return record.status


def test_satisfies_the_protocol(clock: ManualClock) -> None:
    assert isinstance(SimulatedExecutor(clock), Executor)


def test_a_job_acknowledges_reports_progress_and_finishes_after_its_latency(
    clock: ManualClock,
) -> None:
    spec = JobSpec(latency=timedelta(minutes=30), usage=COST, progress_reports=3, artifacts=("r",))
    executor = SimulatedExecutor(clock, spec)
    aid = send(executor)

    [ack] = executor.reports()
    assert ack.outcome.status is OutcomeStatus.PROGRESS
    assert ack.outcome.job_id == JobId("simulator-1")
    assert ack.outcome.usage == Usage()
    assert ack.report_id == "simulator-1/0"
    assert ack.reported_at == clock.now()

    clock.advance(timedelta(minutes=10))
    [mid] = executor.reports()
    assert mid.sequence == 1
    assert mid.outcome.usage == Usage(gpu_hours=2 / 3)
    assert status(executor, aid) is JobStatus.RUNNING

    clock.advance(timedelta(minutes=20))
    *_, final = executor.reports()
    assert final.outcome.status is OutcomeStatus.SUCCEEDED
    assert final.outcome.usage == COST
    assert final.outcome.artifacts == ("r",)
    record = executor.job(aid)
    assert record is not None
    assert record.status is JobStatus.SUCCEEDED
    assert record.final == final
    assert executor.reports() == []


def test_jobs_with_different_latencies_finish_out_of_order(clock: ManualClock) -> None:
    slow = JobSpec(latency=timedelta(hours=2))
    fast = JobSpec(latency=timedelta(minutes=5))
    executor = SimulatedExecutor(clock, lambda g, _: slow if g.id == "first" else fast)
    send(executor, "first")
    send(executor, "second")
    executor.reports()
    clock.advance(timedelta(minutes=5))
    assert summary(executor.reports()) == [("second", 1, "succeeded")]
    assert executor.running() == [GoalId("first")]
    clock.advance(timedelta(hours=2))
    assert summary(executor.reports()) == [("first", 1, "succeeded")]


def test_failures_come_from_the_spec_or_the_failure_rate(clock: ManualClock) -> None:
    doomed = SimulatedExecutor(clock, JobSpec(succeeds=False, artifacts=("r",)))
    send(doomed)
    clock.advance(timedelta(hours=1))
    *_, final = doomed.reports()
    assert final.outcome.status is OutcomeStatus.FAILED
    assert final.outcome.artifacts == ()

    flaky = SimulatedExecutor(clock, failure_rate=1.0)
    aid = send(flaky)
    clock.advance(timedelta(hours=1))
    assert status(flaky, aid) is JobStatus.FAILED


def test_the_final_report_can_carry_evidence(clock: ManualClock) -> None:
    executor = SimulatedExecutor(clock, JobSpec(latency=timedelta(0), claim="run C finished"))
    send(executor)
    *_, final = executor.reports()
    [evidence] = final.outcome.evidence
    assert (evidence.source, evidence.claim) == ("simulator", "run C finished")


def test_dispatching_the_same_attempt_again_starts_no_second_job(clock: ManualClock) -> None:
    executor = SimulatedExecutor(clock)
    aid = send(executor)
    send(executor)
    assert executor.started == [aid]
    assert len(executor.reports()) == 1


def test_reorder_and_redelivery_are_seeded(clock: ManualClock) -> None:
    def run(seed: int) -> list[tuple[str, int | None, str]]:
        executor = SimulatedExecutor(
            clock, JobSpec(latency=timedelta(0), progress_reports=4), reorder=True, seed=seed
        )
        send(executor)
        return summary(executor.reports())

    in_order = [("g", n, "progress") for n in range(4)] + [("g", 4, "succeeded")]
    assert sorted(run(1), key=lambda r: r[1] or 0) == in_order
    assert run(1) == run(1)
    assert any(run(seed) != in_order for seed in range(5))

    echo = SimulatedExecutor(clock, JobSpec(latency=timedelta(0)), redeliver_rate=1.0)
    send(echo)
    ids = [r.report_id for r in echo.reports()]
    assert ids == ["simulator-1/0", "simulator-1/1", "simulator-1/0", "simulator-1/1"]


def test_jitter_only_delays(clock: ManualClock) -> None:
    executor = SimulatedExecutor(
        clock, JobSpec(latency=timedelta(minutes=10)), jitter=timedelta(minutes=5), seed=3
    )
    aid = send(executor)
    clock.advance(timedelta(minutes=10) - timedelta(seconds=1))
    assert status(executor, aid) is not JobStatus.SUCCEEDED
    clock.advance(timedelta(minutes=5, seconds=1))
    assert status(executor, aid) is JobStatus.SUCCEEDED


def test_forget_loses_the_job_and_its_reports(clock: ManualClock) -> None:
    executor = SimulatedExecutor(clock)
    aid = send(executor)
    executor.forget(aid)
    assert executor.job(aid) is None
    assert executor.reports() == []


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"failure_rate": 1.5}, "failure_rate"),
        ({"redeliver_rate": -0.1}, "redeliver_rate"),
        ({"jitter": timedelta(seconds=-1)}, "jitter"),
    ],
)
def test_rejects_bad_settings(clock: ManualClock, kwargs: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        SimulatedExecutor(clock, **kwargs)  # type: ignore[arg-type]


def test_spec_validation() -> None:
    with pytest.raises(ValueError, match="latency"):
        JobSpec(latency=timedelta(seconds=-1))
    with pytest.raises(ValueError, match="at least once"):
        JobSpec(progress_reports=0)


def test_the_final_evidence_can_record_facts(clock: ManualClock) -> None:
    spec = JobSpec(latency=timedelta(0), claim="run C finished", data={"eval_split": "split-1"})
    executor = SimulatedExecutor(clock, spec)
    send(executor)
    *_, final = executor.reports()
    assert dict(final.outcome.evidence[0].data) == {"eval_split": "split-1"}
