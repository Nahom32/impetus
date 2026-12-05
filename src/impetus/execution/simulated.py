"""A simulated executor for tests, scenarios, and the evaluation harness.

Jobs take simulated time on an injected clock, cost what their spec says, can
fail, and report progress before their final result. A job stopped partway
reports how much of the goal's work was done, and the goal's next attempt
continues from there: it takes, and costs, only what remains, plus a re-ramp
(``resume_latency`` and ``resume_usage``) for picking the work up again. Reports become available
as the clock passes their due time; jobs with different latencies therefore
finish out of order, and ``reorder`` and ``redeliver_rate`` shuffle and repeat
deliveries the way an unreliable callback channel might. A seed makes every run
reproducible.
"""

import heapq
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from impetus.core.budget import Allowance, Usage
from impetus.core.ids import AttemptId, GoalId, JobId
from impetus.core.protocols import Clock
from impetus.core.records import Evidence, Goal, Outcome, OutcomeStatus
from impetus.execution.executor import JobRecord, JobStatus, Report


@dataclass(frozen=True, slots=True, kw_only=True)
class JobSpec:
    """How one simulated job behaves."""

    latency: timedelta = timedelta(minutes=10)
    """From submission to the final report."""
    usage: Usage = field(default_factory=Usage)
    """What the job costs in total."""
    succeeds: bool = True
    progress_reports: int = 1
    """Reports before the final one. The first arrives at submission and names
    the job; the rest are spread evenly over its latency."""
    artifacts: tuple[str, ...] = ()
    """Produced on success."""
    claim: str | None = None
    """If given, the final report carries it as evidence."""
    data: Mapping[str, object] = field(default_factory=dict)
    """Facts the evidence records, e.g. ``{"eval_split": "split-1"}``."""

    def __post_init__(self) -> None:
        if self.latency < timedelta(0):
            raise ValueError("latency must not be negative")
        if self.progress_reports < 1:
            raise ValueError("a job reports at least once before it finishes")


type Script = Callable[[Goal, AttemptId], JobSpec]
"""Chooses the spec for each dispatched attempt."""


@dataclass(slots=True)
class _Job:
    record: JobRecord
    finishes_at: datetime
    final: Report
    done_before: float = 0.0
    """The share of the goal's work already done when this attempt started."""


def _scaled(usage: Usage, fraction: float) -> Usage:
    return Usage({resource: amount * fraction for resource, amount in usage})


class SimulatedExecutor:
    """An in-process executor whose jobs run on simulated time.

    ``failure_rate`` fails that share of otherwise successful jobs, ``jitter``
    adds up to that much to each job's latency, ``reorder`` shuffles reports
    that become due together, and ``redeliver_rate`` delivers that share of
    reports twice.
    """

    def __init__(
        self,
        clock: Clock,
        script: JobSpec | Script | None = None,
        *,
        failure_rate: float = 0.0,
        jitter: timedelta = timedelta(0),
        reorder: bool = False,
        redeliver_rate: float = 0.0,
        seed: int = 0,
        name: str = "simulator",
        resume_latency: timedelta = timedelta(0),
        resume_usage: Usage | None = None,
    ) -> None:
        for label, rate in (("failure_rate", failure_rate), ("redeliver_rate", redeliver_rate)):
            if not 0.0 <= rate <= 1.0:
                raise ValueError(f"{label} must be between 0 and 1")
        if jitter < timedelta(0):
            raise ValueError("jitter must not be negative")
        if resume_latency < timedelta(0):
            raise ValueError("resume_latency must not be negative")
        self._resume_latency = resume_latency
        self._resume_usage = resume_usage or Usage()
        spec = script if script is not None else JobSpec()
        self._script: Script = spec if callable(spec) else (lambda _goal, _attempt: spec)
        self._clock = clock
        self._failure_rate = failure_rate
        self._jitter = jitter
        self._reorder = reorder
        self._redeliver_rate = redeliver_rate
        self._random = random.Random(seed)
        self.name = name
        self._jobs: dict[AttemptId, _Job] = {}
        self._queue: list[tuple[datetime, int, Report]] = []
        self._order = 0
        self.cancelled: list[AttemptId] = []
        """Attempts whose jobs were stopped before they finished."""
        self.stopped_at: dict[AttemptId, datetime] = {}
        """When each stopped attempt's job was stopped."""
        self.started: list[AttemptId] = []
        """Attempts in the order their jobs started; a repeat would be a duplicate execution."""
        self._progress: dict[GoalId, float] = {}
        """The share of each stopped goal's work done so far, for its next attempt."""

    # ------------------------------------------------------------------ Executor

    def dispatch(self, goal: Goal, allowance: Allowance, attempt_id: AttemptId) -> None:
        if attempt_id in self._jobs:
            return  # the same attempt again: never a second job
        if allowance.goal_id != goal.id:
            raise ValueError("allowance belongs to a different goal")
        spec = self._script(goal, attempt_id)
        done_before = self._progress.pop(goal.id, 0.0)
        if done_before:
            remaining = 1.0 - done_before
            spec = replace(
                spec,
                latency=spec.latency * remaining + self._resume_latency,
                usage=_scaled(spec.usage, remaining) + self._resume_usage,
            )
        now = self._clock.now()
        job_id = JobId(f"{self.name}-{len(self.started) + 1}")
        latency = spec.latency + self._random.random() * self._jitter
        succeeds = spec.succeeds and self._random.random() >= self._failure_rate
        finishes_at = now + latency

        def report(seq: int, status: OutcomeStatus, at: datetime, usage: Usage) -> Report:
            final = status is not OutcomeStatus.PROGRESS
            evidence: tuple[Evidence, ...] = ()
            if final and spec.claim is not None:
                evidence = (
                    Evidence(source=self.name, claim=spec.claim, observed_at=at, data=spec.data),
                )
            return Report(
                outcome=Outcome(
                    goal_id=goal.id,
                    attempt_id=attempt_id,
                    status=status,
                    job_id=job_id,
                    evidence=evidence,
                    artifacts=spec.artifacts if status is OutcomeStatus.SUCCEEDED else (),
                    usage=usage,
                ),
                reported_at=at,
                report_id=f"{job_id}/{seq}",
                sequence=seq,
            )

        n = spec.progress_reports
        for seq in range(n):
            fraction = seq / n
            self._schedule(
                report(
                    seq,
                    OutcomeStatus.PROGRESS,
                    now + latency * fraction,
                    _scaled(spec.usage, fraction),
                )
            )
        status = OutcomeStatus.SUCCEEDED if succeeds else OutcomeStatus.FAILED
        final = report(n, status, finishes_at, spec.usage)
        self._schedule(final)
        record = JobRecord(
            attempt_id=attempt_id,
            goal_id=goal.id,
            job_id=job_id,
            status=JobStatus.QUEUED,
            submitted_at=now,
        )
        self._jobs[attempt_id] = _Job(record, finishes_at, final, done_before)
        self.started.append(attempt_id)

    def cancel(self, attempt_id: AttemptId, reason: str) -> bool:
        """Stop a running job now: it reports ``cancelled`` with the share of its
        cost used so far and how much of the goal's work is done (as evidence,
        ``data["progress"]`` between 0 and 1), and nothing after that. The goal's
        next attempt continues from that point."""
        job = self._jobs.get(attempt_id)
        now = self._clock.now()
        if job is None or now >= job.finishes_at:
            return False
        started, total = job.record.submitted_at, job.finishes_at - job.record.submitted_at
        fraction = (now - started) / total if total else 1.0
        self._queue = [
            q for q in self._queue if q[2].outcome.attempt_id != attempt_id or q[0] <= now
        ]
        heapq.heapify(self._queue)
        outcome = job.final.outcome
        progress = job.done_before + (1.0 - job.done_before) * fraction
        self._progress[outcome.goal_id] = progress
        stopped = Evidence(
            source=self.name,
            claim=f"stopped with {progress:.0%} of the work done",
            observed_at=now,
            data={"progress": progress},
        )
        cancelled = Report(
            outcome=replace(
                outcome,
                status=OutcomeStatus.CANCELLED,
                evidence=(stopped,),
                artifacts=(),
                usage=_scaled(outcome.usage, fraction),
            ),
            reported_at=now,
            report_id=f"{outcome.job_id}/cancelled",
            sequence=job.final.sequence,
        )
        self._schedule(cancelled)
        job.final, job.finishes_at = cancelled, now
        self.cancelled.append(attempt_id)
        self.stopped_at[attempt_id] = now
        return True

    def job(self, attempt_id: AttemptId) -> JobRecord | None:
        job = self._jobs.get(attempt_id)
        if job is None:
            return None
        now = self._clock.now()
        if now < job.finishes_at:
            status = JobStatus.RUNNING if now > job.record.submitted_at else JobStatus.QUEUED
            return replace(job.record, status=status)
        return replace(
            job.record, status=JobStatus(job.final.outcome.status.value), final=job.final
        )

    def usage(self, attempt_id: AttemptId) -> Usage | None:
        """What the attempt's job costs: what it used if it was stopped, and
        otherwise its full cost, a resumed job's being what remained plus the
        re-ramp. ``None`` if there is no such job."""
        job = self._jobs.get(attempt_id)
        return None if job is None else job.final.outcome.usage

    def reports(self) -> Sequence[Report]:
        now = self._clock.now()
        due: list[Report] = []
        while self._queue and self._queue[0][0] <= now:
            due.append(heapq.heappop(self._queue)[2])
        if self._redeliver_rate:
            due += [r for r in due if self._random.random() < self._redeliver_rate]
        if self._reorder:
            self._random.shuffle(due)
        return due

    # ------------------------------------------------------- simulation controls

    def forget(self, attempt_id: AttemptId) -> None:
        """Lose all trace of an attempt, as an executor that lost a job would."""
        self._jobs.pop(attempt_id, None)
        self._queue = [q for q in self._queue if q[2].outcome.attempt_id != attempt_id]
        heapq.heapify(self._queue)

    def next_report_at(self) -> datetime | None:
        """When the next report becomes due, so a simulation can skip ahead to it."""
        return self._queue[0][0] if self._queue else None

    def running(self) -> list[GoalId]:
        """Goals with a job that has not finished yet."""
        now = self._clock.now()
        return [j.record.goal_id for j in self._jobs.values() if now < j.finishes_at]

    def _schedule(self, report: Report) -> None:
        heapq.heappush(self._queue, (report.reported_at, self._order, report))
        self._order += 1
