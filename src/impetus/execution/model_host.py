"""A host planner backed by a language model.

Each brief becomes one call to a ``ModelClient``: the rendered brief is the
prompt and the reply is the job's summary, reported as evidence. ``submit``
only queues the brief, so dispatch returns promptly; the calls are made when
the runtime next asks for updates. A call is refused, and the job failed,
if the client estimates it would cost more than the attempt's allowance, so a
model host stays within budget like any other executor.

Jobs live in memory: after a restart the host has no record of them, and
reconciliation reports those attempts as failed so they can be tried again.
"""

from collections.abc import Sequence
from dataclasses import replace

from impetus.core.budget import Usage
from impetus.core.ids import AttemptId, JobId
from impetus.core.protocols import Clock, ModelClient
from impetus.execution.executor import JobStatus
from impetus.execution.host import Brief, HostJob

SYSTEM = (
    "You are the planner for one goal of a larger agent. Work toward the goal "
    "with the capability named, stay within the spending limit, and reply with "
    "a short account of what you found or produced."
)


class ModelHost:
    def __init__(self, client: ModelClient, clock: Clock, *, system: str = SYSTEM) -> None:
        self._client = client
        self._clock = clock
        self._system = system
        self._jobs: dict[AttemptId, HostJob] = {}
        self._queued: list[Brief] = []
        self._changed: list[HostJob] = []

    def submit(self, brief: Brief) -> JobId:
        if brief.attempt_id in self._jobs:
            return self._jobs[brief.attempt_id].job_id
        now = self._clock.now()
        job = HostJob(
            job_id=JobId(f"{self._client.provider}-{len(self._jobs) + 1}"),
            attempt_id=brief.attempt_id,
            goal_id=brief.goal_id,
            status=JobStatus.QUEUED,
            submitted_at=now,
            updated_at=now,
        )
        self._record(job)
        self._queued.append(brief)
        return job.job_id

    def cancel(self, attempt_id: AttemptId, reason: str) -> bool:
        """Drop a queued call before it is made; a call already made stays finished."""
        job = self._jobs.get(attempt_id)
        if job is None or job.status.is_finished:
            return False
        self._queued = [b for b in self._queued if b.attempt_id != attempt_id]
        self._finish(job, JobStatus.CANCELLED, summary=f"cancelled: {reason}")
        return True

    def lookup(self, attempt_id: AttemptId) -> HostJob | None:
        return self._jobs.get(attempt_id)

    def updates(self) -> Sequence[HostJob]:
        queued, self._queued = self._queued, []
        for brief in queued:
            self._run(brief)
        changed, self._changed = self._changed, []
        return changed

    def _run(self, brief: Brief) -> None:
        job = self._jobs[brief.attempt_id]
        prompt = brief.render()
        estimate = self._client.estimate(prompt, system=self._system)
        if not estimate.fits_within(brief.allowance):
            self._finish(
                job,
                JobStatus.FAILED,
                summary=f"not run: the model call would cost {estimate}, "
                f"more than the allowance {brief.allowance}",
            )
            return
        try:
            reply = self._client.complete(prompt, system=self._system)
        except Exception as exc:
            self._finish(job, JobStatus.FAILED, summary=f"model call failed: {exc}")
            return
        self._finish(job, JobStatus.SUCCEEDED, summary=reply.text.strip(), usage=reply.usage)

    def _finish(
        self, job: HostJob, status: JobStatus, *, summary: str, usage: Usage | None = None
    ) -> None:
        self._record(
            replace(
                job,
                status=status,
                updated_at=self._clock.now(),
                revision=job.revision + 1,
                summary=summary,
                usage=job.usage if usage is None else usage,
            )
        )

    def _record(self, job: HostJob) -> None:
        self._jobs[job.attempt_id] = job
        self._changed.append(job)
