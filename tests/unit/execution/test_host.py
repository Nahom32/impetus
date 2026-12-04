from datetime import timedelta
from typing import Any

import pytest

from impetus.commitment.manager import CommitmentManager
from impetus.core.budget import Allowance, Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import AttemptId, GoalId, JobId, attempt_id
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import GoalStore
from impetus.core.records import Checkpoint, Goal, OutcomeStatus
from impetus.events.apply import EventProcessor
from impetus.execution.executor import Executor, JobStatus
from impetus.execution.host import Brief, Host, HostExecutor, StubHost
from impetus.runtime.execution import ExecutionStage
from tests.factories import NOW, evidence, goal
from tests.unit.execution.helpers import pending

G = GoalId("g")
AID = attempt_id(G, 1)
ALLOWANCE = Allowance(goal_id=G, amount=Usage(gpu_hours=2, minutes=30))


def active(**overrides: Any) -> Goal:
    fields: dict[str, Any] = {"allowance": ALLOWANCE, "attempts": 1}
    return goal("g", GoalState.ACTIVE, **(fields | overrides))


def dispatched(clock: ManualClock) -> tuple[StubHost, HostExecutor]:
    host = StubHost(clock)
    executor = HostExecutor(host)
    executor.dispatch(active(), ALLOWANCE, AID)
    return host, executor


def test_satisfy_the_protocols(clock: ManualClock) -> None:
    host = StubHost(clock)
    assert isinstance(host, Host)
    assert isinstance(HostExecutor(host), Executor)


def test_the_brief_tells_the_host_what_to_do_and_what_is_known() -> None:
    g = active(
        target_outcome="validate finished runs",
        success_check="both runs use the same eval split",
        evidence=(evidence("run A finished"), evidence("run B finished")),
        checkpoint=Checkpoint(summary="interrupted by urgent: deadline", saved_at=NOW),
    )
    brief = Brief.for_attempt(g, ALLOWANCE, AID)
    assert brief.render() == (
        "Goal: validate finished runs\n"
        "Done when: both runs use the same eval split\n"
        "Use: validate\n"
        "Spend at most: 2 gpu_hours, 30 minutes\n"
        "Resuming: interrupted by urgent: deadline\n"
        "Already known:\n"
        "- run A finished\n"
        "- run B finished"
    )


def test_an_attempt_is_submitted_once(clock: ManualClock) -> None:
    host, executor = dispatched(clock)
    executor.dispatch(active(), ALLOWANCE, AID)
    assert [b.attempt_id for b in host.briefs] == [AID]
    assert host.submit(host.briefs[0]) == JobId("stub-1")
    assert len(host.briefs) == 1


def test_host_updates_become_reports(clock: ManualClock) -> None:
    host, executor = dispatched(clock)
    [queued] = executor.reports()
    assert queued.outcome.status is OutcomeStatus.PROGRESS
    assert queued.outcome.job_id == JobId("stub-1")
    assert (queued.report_id, queued.sequence) == ("stub-1/0", 0)

    clock.advance(timedelta(minutes=5))
    host.start(AID, usage=Usage(gpu_hours=0.5))
    [running] = executor.reports()
    assert running.outcome.usage == Usage(gpu_hours=0.5)
    assert running.reported_at == clock.now()

    host.finish(AID, usage=Usage(gpu_hours=1.5), artifacts=("report.md",), summary="splits match")
    [done] = executor.reports()
    assert done.outcome.status is OutcomeStatus.SUCCEEDED
    assert done.outcome.artifacts == ("report.md",)
    assert [(e.source, e.claim) for e in done.outcome.evidence] == [("host", "splits match")]
    assert executor.reports() == []

    record = executor.job(AID)
    assert record is not None
    assert record.status is JobStatus.SUCCEEDED
    assert record.final == done


def test_job_lookup(clock: ManualClock) -> None:
    host, executor = dispatched(clock)
    assert executor.job(AttemptId("other/attempt-1")) is None
    record = executor.job(AID)
    assert record is not None
    assert (record.status, record.final) == (JobStatus.QUEUED, None)
    host.finish(AID, JobStatus.FAILED)
    failed = executor.job(AID)
    assert failed is not None
    assert failed.final is not None
    assert failed.final.outcome.status is OutcomeStatus.FAILED
    assert failed.final.outcome.evidence == ()


def test_stub_host_refuses_impossible_moves(clock: ManualClock) -> None:
    host, _ = dispatched(clock)
    with pytest.raises(ValueError, match="not a finished status"):
        host.finish(AID, JobStatus.RUNNING)
    host.finish(AID)
    with pytest.raises(ValueError, match="already finished"):
        host.start(AID)


def test_end_to_end_through_the_store_and_a_restart(store: GoalStore, clock: ManualClock) -> None:
    pending(store, "g")
    host = StubHost(clock)
    processor = EventProcessor(store, clock)
    ExecutionStage(store, processor, HostExecutor(host)).send()
    host.finish(AID, usage=Usage(gpu_hours=1), summary="splits match")

    # The agent restarts; the host kept its jobs.
    restarted = ExecutionStage(store, processor, HostExecutor(host))
    reconciliation, collected = restarted.reconcile(clock.now())
    assert [r.outcome.status for r in reconciliation.replayed] == [OutcomeStatus.SUCCEEDED]
    assert len(host.briefs) == 1
    assert [a.duplicate for a in restarted.collect().applied] == [False, True]

    with store.transaction() as uow:
        CommitmentManager().review(uow, clock.now())
    g = store.snapshot().goal(G)
    assert g.state is GoalState.SATISFIED
    assert g.evidence[0].claim == "splits match"
    assert collected.applied[0].event.provenance.external_ref == "stub-1/1"
