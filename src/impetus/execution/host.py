"""Backend for a host planner: the agent framework that actually does the work.

The core decides *which* goal to pursue and with what allowance; the host
decides *how*. ``HostExecutor`` turns each dispatched attempt into a ``Brief``
the host can act on, and turns what the host says about its jobs back into
reports. A ``Host`` only has to accept briefs, find a job by attempt ID, and
say what changed; ``StubHost`` is an in-memory one whose jobs tests finish by
hand.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Protocol, runtime_checkable

from impetus.core.budget import Allowance, Usage
from impetus.core.ids import AttemptId, GoalId, JobId
from impetus.core.protocols import Clock
from impetus.core.records import Evidence, Goal, Outcome, OutcomeStatus
from impetus.execution.executor import JobRecord, JobStatus, Report


@dataclass(frozen=True, slots=True, kw_only=True)
class Brief:
    """What the host planner is asked to do for one attempt."""

    attempt_id: AttemptId
    goal_id: GoalId
    target_outcome: str
    success_check: str
    capability: str
    allowance: Usage
    evidence: tuple[str, ...] = ()
    """Claims already established, so the host does not redo that work."""
    resume_note: str = ""
    """Where an interrupted goal left off."""

    @classmethod
    def for_attempt(cls, goal: Goal, allowance: Allowance, attempt_id: AttemptId) -> "Brief":
        return cls(
            attempt_id=attempt_id,
            goal_id=goal.id,
            target_outcome=goal.target_outcome,
            success_check=goal.success_check,
            capability=goal.required_capability,
            allowance=allowance.amount,
            evidence=tuple(e.claim for e in goal.evidence),
            resume_note=goal.checkpoint.summary if goal.checkpoint else "",
        )

    def render(self) -> str:
        """The brief as instructions for a planner that reads text."""
        limits = ", ".join(f"{amount:g} {resource}" for resource, amount in self.allowance)
        lines = [
            f"Goal: {self.target_outcome}",
            f"Done when: {self.success_check}",
            f"Use: {self.capability}",
            f"Spend at most: {limits or 'nothing'}",
        ]
        if self.resume_note:
            lines.append(f"Resuming: {self.resume_note}")
        if self.evidence:
            lines.append("Already known:")
            lines.extend(f"- {claim}" for claim in self.evidence)
        return "\n".join(lines)


@dataclass(frozen=True, slots=True, kw_only=True)
class HostJob:
    """The host's view of one job, as of ``updated_at``."""

    job_id: JobId
    attempt_id: AttemptId
    goal_id: GoalId
    status: JobStatus
    submitted_at: datetime
    updated_at: datetime
    revision: int = 0
    """Increases with every change the host reports."""
    usage: Usage = field(default_factory=Usage)
    """Cumulative usage so far."""
    artifacts: tuple[str, ...] = ()
    summary: str = ""
    """The host's account of what it did, reported as evidence when the job ends."""
    data: Mapping[str, object] = field(default_factory=dict, hash=False)
    """Facts the job established, recorded in that evidence for motives to read."""


@runtime_checkable
class Host(Protocol):
    def submit(self, brief: Brief) -> JobId:
        """Start a job for ``brief`` and return promptly."""
        ...

    def lookup(self, attempt_id: AttemptId) -> HostJob | None:
        """The job started for an attempt; hosts keep this across restarts."""
        ...

    def updates(self) -> Sequence[HostJob]:
        """Jobs that changed since the last call, each as of the change."""
        ...


class HostExecutor:
    """Adapts a ``Host`` to the ``Executor`` interface.

    A host may also offer ``cancel(attempt_id, reason) -> bool``; that is
    checked when the executor is made, and ``cancellable`` says whether it can.
    """

    def __init__(self, host: Host, *, name: str = "host") -> None:
        self._host = host
        self.name = name
        cancel = getattr(host, "cancel", None)
        self._cancel = cancel if callable(cancel) else None
        self.cancellable = self._cancel is not None

    def cancel(self, attempt_id: AttemptId, reason: str) -> bool:
        if self._cancel is None:
            return False
        return bool(self._cancel(attempt_id, reason))

    def dispatch(self, goal: Goal, allowance: Allowance, attempt_id: AttemptId) -> None:
        if allowance.goal_id != goal.id:
            raise ValueError("allowance belongs to a different goal")
        if self._host.lookup(attempt_id) is None:
            self._host.submit(Brief.for_attempt(goal, allowance, attempt_id))

    def job(self, attempt_id: AttemptId) -> JobRecord | None:
        job = self._host.lookup(attempt_id)
        if job is None:
            return None
        return JobRecord(
            attempt_id=job.attempt_id,
            goal_id=job.goal_id,
            job_id=job.job_id,
            status=job.status,
            submitted_at=job.submitted_at,
            final=self._report(job) if job.status.is_finished else None,
        )

    def reports(self) -> Sequence[Report]:
        return [self._report(job) for job in self._host.updates()]

    def _report(self, job: HostJob) -> Report:
        finished = job.status.is_finished
        status = OutcomeStatus(job.status.value) if finished else OutcomeStatus.PROGRESS
        evidence: tuple[Evidence, ...] = ()
        if finished and job.summary.strip():
            evidence = (
                Evidence(
                    source=self.name, claim=job.summary, observed_at=job.updated_at, data=job.data
                ),
            )
        return Report(
            outcome=Outcome(
                goal_id=job.goal_id,
                attempt_id=job.attempt_id,
                status=status,
                job_id=job.job_id,
                evidence=evidence,
                artifacts=job.artifacts,
                usage=job.usage,
            ),
            reported_at=job.updated_at,
            report_id=f"{job.job_id}/{job.revision}",
            sequence=job.revision,
        )


class StubHost:
    """An in-memory host. Jobs move only when a test calls ``start`` or ``finish``."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._jobs: dict[AttemptId, HostJob] = {}
        self._changed: list[HostJob] = []
        self.briefs: list[Brief] = []

    def submit(self, brief: Brief) -> JobId:
        if brief.attempt_id in self._jobs:
            return self._jobs[brief.attempt_id].job_id
        now = self._clock.now()
        job = HostJob(
            job_id=JobId(f"stub-{len(self._jobs) + 1}"),
            attempt_id=brief.attempt_id,
            goal_id=brief.goal_id,
            status=JobStatus.QUEUED,
            submitted_at=now,
            updated_at=now,
        )
        self.briefs.append(brief)
        self._record(job)
        return job.job_id

    def lookup(self, attempt_id: AttemptId) -> HostJob | None:
        return self._jobs.get(attempt_id)

    def updates(self) -> Sequence[HostJob]:
        changed, self._changed = self._changed, []
        return changed

    def cancel(self, attempt_id: AttemptId, reason: str) -> bool:
        job = self._jobs.get(attempt_id)
        if job is None or job.status.is_finished:
            return False
        self._update(attempt_id, JobStatus.CANCELLED, usage=None, summary=f"cancelled: {reason}")
        return True

    def start(self, attempt_id: AttemptId, *, usage: Usage | None = None) -> HostJob:
        return self._update(attempt_id, JobStatus.RUNNING, usage=usage)

    def finish(
        self,
        attempt_id: AttemptId,
        status: JobStatus = JobStatus.SUCCEEDED,
        *,
        usage: Usage | None = None,
        artifacts: tuple[str, ...] = (),
        summary: str = "",
    ) -> HostJob:
        if not status.is_finished:
            raise ValueError(f"{status} is not a finished status")
        return self._update(attempt_id, status, usage=usage, artifacts=artifacts, summary=summary)

    def _update(
        self,
        attempt_id: AttemptId,
        status: JobStatus,
        *,
        usage: Usage | None,
        artifacts: tuple[str, ...] = (),
        summary: str = "",
    ) -> HostJob:
        job = self._jobs[attempt_id]
        if job.status.is_finished:
            raise ValueError(f"job {job.job_id} has already finished")
        return self._record(
            replace(
                job,
                status=status,
                updated_at=self._clock.now(),
                revision=job.revision + 1,
                usage=job.usage if usage is None else usage,
                artifacts=artifacts or job.artifacts,
                summary=summary or job.summary,
            )
        )

    def _record(self, job: HostJob) -> HostJob:
        self._jobs[job.attempt_id] = job
        self._changed.append(job)
        return job
