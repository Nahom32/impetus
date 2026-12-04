"""Event delivery as executors and channels really behave: repeated, reordered, late.

Each scenario runs against every store; restart scenarios use a SQLite file.
"""

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import AttemptId, GoalId, JobId
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.protocols import GoalStore
from impetus.core.records import Goal, OutcomeStatus, WakeOnJob
from impetus.events.apply import EventProcessor
from impetus.events.sources.callback import Callback
from impetus.events.sources.user import UserRequest
from impetus.store.sqlite.store import SQLiteGoalStore
from tests.factories import HELD, JOB, NOW, OBJ, evidence, goal, held, seed

A, B = GoalId("a"), GoalId("b")
JOB_A, JOB_B = JOB, JobId("job_2")


@pytest.fixture
def processor(store: GoalStore, clock: ManualClock) -> EventProcessor:
    return EventProcessor(store, clock)


def report(
    status: OutcomeStatus = OutcomeStatus.SUCCEEDED,
    goal_id: GoalId = A,
    job_id: JobId = JOB_A,
    **overrides: Any,
) -> Callback:
    fields: dict[str, Any] = {
        "goal_id": goal_id,
        "attempt_id": AttemptId(f"{goal_id}/attempt-1"),
        "status": status,
        "reported_at": NOW,
        "job_id": job_id,
        "usage": Usage(gpu_hours=2),
    }
    return Callback(**(fields | overrides))


def blocked_on(goal_id: GoalId, job_id: JobId) -> Goal:
    return goal(
        goal_id,
        GoalState.BLOCKED,
        allowance=held(goal_id),
        wake_conditions=(WakeOnJob(job_id),),
        outstanding_jobs=frozenset({job_id}),
    )


def spent(store: GoalStore) -> Usage:
    return store.snapshot().objective(OBJ).budget.spent


def reserved(store: GoalStore) -> Usage:
    return store.snapshot().objective(OBJ).budget.reserved


# --------------------------------------------------------- duplicate delivery


def test_redelivered_result_applies_once(
    store: GoalStore, processor: EventProcessor, clock: ManualClock
) -> None:
    seed(store, blocked_on(A, JOB_A))
    first = processor.ingest(report(evidence=(evidence("run finished"),)))
    for _ in range(3):
        clock.advance(timedelta(seconds=10))
        assert processor.ingest(report(evidence=(evidence("run finished"),))).duplicate

    assert not first.duplicate
    snap = store.snapshot()
    assert spent(store) == Usage(gpu_hours=2)
    assert snap.goal(A).evidence.count(evidence("run finished")) == 1
    assert snap.goal(A).state is GoalState.READY


def test_result_resent_under_a_new_report_id_settles_once(
    store: GoalStore, processor: EventProcessor
) -> None:
    seed(store, blocked_on(A, JOB_A))
    processor.ingest(report(external_ref="r1"))
    retried = processor.ingest(report(external_ref="r2"))

    assert not retried.duplicate
    assert retried.result is not None
    assert retried.result.settled is None
    assert "already reported succeeded" in retried.result.notes[0]
    assert spent(store) == Usage(gpu_hours=2)


def test_repeated_user_message_is_one_request(store: GoalStore, processor: EventProcessor) -> None:
    seed(store)
    request = UserRequest(principal="ana", text="compare them", message_id="m1")
    assert not processor.ingest(request).duplicate
    assert processor.ingest(request).duplicate


def test_redelivery_after_restart_is_recognised(tmp_path: Path) -> None:
    path = tmp_path / "impetus.db"
    clock = ManualClock(NOW)
    with SQLiteGoalStore(path, clock=clock) as store:
        seed(store, blocked_on(A, JOB_A))
        EventProcessor(store, clock).ingest(report())

    clock.advance(timedelta(hours=1))
    with SQLiteGoalStore(path, clock=clock) as store:
        again = EventProcessor(store, clock).ingest(report())
        assert again.duplicate
        assert spent(store) == Usage(gpu_hours=2)


# ------------------------------------------------------ out-of-order callbacks


def test_progress_after_the_result_is_ignored(store: GoalStore, processor: EventProcessor) -> None:
    seed(store, blocked_on(A, JOB_A))
    processor.ingest(report())
    after_result = store.snapshot()

    stale = processor.ingest(
        report(OutcomeStatus.PROGRESS, usage=Usage(gpu_hours=1), evidence=(evidence("50%"),))
    )
    assert stale.result is not None
    assert "already reported succeeded" in stale.result.notes[0]
    snap = store.snapshot()
    assert snap.goal(A) == after_result.goal(A)
    assert snap.goal(A).outstanding_jobs == frozenset()  # the finished job is not re-registered
    assert spent(store) == Usage(gpu_hours=2)


def test_first_final_report_wins(store: GoalStore, processor: EventProcessor) -> None:
    seed(store, blocked_on(A, JOB_A))
    processor.ingest(report(OutcomeStatus.FAILED, usage=Usage(gpu_hours=1)))
    contradicting = processor.ingest(report(OutcomeStatus.SUCCEEDED))

    assert contradicting.result is not None
    assert "already reported failed" in contradicting.result.notes[0]
    assert spent(store) == Usage(gpu_hours=1)
    claims = [e.claim for e in store.snapshot().goal(A).evidence]
    assert f"attempt {A}/attempt-1 failed" in claims
    assert f"attempt {A}/attempt-1 succeeded" not in claims


def test_progress_reports_in_any_order(store: GoalStore, processor: EventProcessor) -> None:
    seed(store, blocked_on(A, JOB_A))
    for seq in (3, 1, 2):
        processor.ingest(
            report(OutcomeStatus.PROGRESS, sequence=seq, evidence=(evidence(f"step {seq}"),))
        )

    snap = store.snapshot()
    assert {e.claim for e in snap.goal(A).evidence} >= {"step 1", "step 2", "step 3"}
    assert snap.goal(A).state is GoalState.BLOCKED
    assert spent(store) == Usage()
    assert reserved(store) == HELD


def test_jobs_finishing_in_reverse_order_wake_their_own_goals(
    store: GoalStore, processor: EventProcessor
) -> None:
    seed(store, blocked_on(A, JOB_A), blocked_on(B, JOB_B), reserved=HELD + HELD)

    woke_b = processor.ingest(report(goal_id=B, job_id=JOB_B))
    assert woke_b.result is not None
    assert woke_b.result.woken == (B,)
    assert store.snapshot().goal(A).state is GoalState.BLOCKED

    woke_a = processor.ingest(report(goal_id=A, job_id=JOB_A))
    assert woke_a.result is not None
    assert woke_a.result.woken == (A,)
    assert spent(store) == Usage(gpu_hours=4)
    assert reserved(store) == Usage(gpu_hours=2)


# ------------------------------------------------------------- late callbacks


def test_callback_for_cancelled_goal_settles_cost_only(
    store: GoalStore, processor: EventProcessor
) -> None:
    seed(store, blocked_on(A, JOB_A))
    with store.transaction() as uow:
        running = uow.snapshot().goal(A)
        uow.save_goal(running.transition(GoalState.CLOSED, closure_reason=ClosureReason.CANCELLED))

    late = processor.ingest(report(usage=Usage(gpu_hours=4)))
    assert late.result is not None
    assert late.result.settled == Usage(gpu_hours=4)
    assert late.result.woken == ()
    snap = store.snapshot()
    assert snap.goal(A).state is GoalState.CLOSED
    assert snap.goal(A).closure_reason is ClosureReason.CANCELLED
    assert snap.goal(A).allowance is None
    assert spent(store) == Usage(gpu_hours=4)
    assert reserved(store) == Usage()

    assert processor.ingest(report(usage=Usage(gpu_hours=4))).duplicate
    assert spent(store) == Usage(gpu_hours=4)


def test_late_callback_for_unknown_goal_is_kept(
    store: GoalStore, processor: EventProcessor
) -> None:
    seed(store)
    orphan = processor.ingest(report(goal_id=GoalId("purged")))
    assert not orphan.duplicate
    assert processor.ingest(report(goal_id=GoalId("purged"))).duplicate
    assert spent(store) == Usage()
