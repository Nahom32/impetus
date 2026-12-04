"""What the commitment core needs from an executor.

An executor accepts dispatched attempts (the core ``PlannerAdapter`` contract),
reports on them later, and answers questions about the jobs it holds. Reports
are plain records here; the runtime turns them into ``OUTCOME`` events, so
progress, failures, artifacts, and actual costs reach the goal store the same
way every other input does.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol, runtime_checkable

from impetus.core.ids import AttemptId, GoalId, JobId
from impetus.core.protocols import PlannerAdapter
from impetus.core.records import Outcome


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def is_finished(self) -> bool:
        return self not in (JobStatus.QUEUED, JobStatus.RUNNING)


@dataclass(frozen=True, slots=True, kw_only=True)
class Report:
    """One progress or result report about a dispatched attempt."""

    outcome: Outcome
    reported_at: datetime
    report_id: str
    """The executor's ID for this report; the same on every redelivery."""
    sequence: int | None = None
    """The report's position among the attempt's reports, if the executor numbers them."""


@dataclass(frozen=True, slots=True, kw_only=True)
class JobRecord:
    """What the executor knows about the job it started for an attempt."""

    attempt_id: AttemptId
    goal_id: GoalId
    job_id: JobId
    status: JobStatus
    submitted_at: datetime
    final: Report | None = None
    """The attempt's final report, once the job has finished."""

    def __post_init__(self) -> None:
        if (self.final is not None) != self.status.is_finished:
            raise ValueError("a final report is required for, and only for, a finished job")


@runtime_checkable
class Cancellable(Protocol):
    """An executor that can stop a running attempt. Optional: impetus checks for
    it, and an executor without it simply lets unwanted jobs finish."""

    def cancel(self, attempt_id: AttemptId, reason: str) -> bool:
        """Stop the attempt's job. Returns False if there is none or it had
        already finished (it stays finished). Cancelling twice is harmless.

        A cancelled job still reports a final ``cancelled`` outcome, with what
        it used, so its cost is settled.
        """
        ...


@runtime_checkable
class Executor(PlannerAdapter, Protocol):
    """A planner adapter that can also be asked about its jobs.

    ``dispatch`` must be idempotent per attempt ID: dispatching an attempt the
    executor already holds must not start a second job.
    """

    def job(self, attempt_id: AttemptId) -> JobRecord | None:
        """The job started for ``attempt_id``, or ``None`` if there is none."""
        ...

    def reports(self) -> Sequence[Report]:
        """Reports that have arrived since the last call, in arrival order."""
        ...
