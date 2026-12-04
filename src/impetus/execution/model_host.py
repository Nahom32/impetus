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

import json
from collections.abc import Mapping, Sequence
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


STRUCTURED = (
    "Reply with a single JSON object and nothing else:"
    ' {"succeeded": true or false, "summary": "<what you found or did>",'
    ' "data": {<the facts you established, as "key": value pairs>}}.'
)


class MalformedReplyError(ValueError):
    """A structured reply is not the JSON object asked for."""


def parse_structured(text: str) -> tuple[bool, str, dict[str, object]]:
    """``(succeeded, summary, data)`` from a structured reply."""
    body = text.strip()
    if body.startswith("```"):
        body = body.strip("`").removeprefix("json").strip()
    try:
        reply = json.loads(body)
    except json.JSONDecodeError as exc:
        raise MalformedReplyError(f"not JSON ({exc.msg})") from None
    if not isinstance(reply, dict):
        raise MalformedReplyError("not a JSON object")
    succeeded, summary, data = reply.get("succeeded"), reply.get("summary"), reply.get("data", {})
    if not isinstance(succeeded, bool):
        raise MalformedReplyError('"succeeded" must be true or false')
    if not isinstance(summary, str) or not summary.strip():
        raise MalformedReplyError('"summary" must be non-empty text')
    if not isinstance(data, dict):
        raise MalformedReplyError('"data" must be an object')
    return succeeded, summary.strip(), {str(k): v for k, v in data.items() if v is not None}


class ModelHost:
    """With ``structured``, each call must reply with JSON naming whether it
    succeeded, a summary, and the facts it established; those facts reach the
    motives as evidence data. A reply that is not that JSON fails the job and is
    kept in ``malformed``."""

    def __init__(
        self,
        client: ModelClient,
        clock: Clock,
        *,
        system: str = SYSTEM,
        structured: bool = False,
    ) -> None:
        self._client = client
        self._clock = clock
        self._system = system + (" " + STRUCTURED if structured else "")
        self._structured = structured
        self.malformed: list[tuple[AttemptId, str]] = []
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
        if not self._structured:
            self._finish(job, JobStatus.SUCCEEDED, summary=reply.text.strip(), usage=reply.usage)
            return
        try:
            succeeded, summary, data = parse_structured(reply.text)
        except MalformedReplyError as exc:
            self.malformed.append((brief.attempt_id, reply.text))
            self._finish(
                job, JobStatus.FAILED, summary=f"malformed reply: {exc}", usage=reply.usage
            )
            return
        status = JobStatus.SUCCEEDED if succeeded else JobStatus.FAILED
        self._finish(job, status, summary=summary, usage=reply.usage, data=data)

    def _finish(
        self,
        job: HostJob,
        status: JobStatus,
        *,
        summary: str,
        usage: Usage | None = None,
        data: Mapping[str, object] | None = None,
    ) -> None:
        self._record(
            replace(
                job,
                status=status,
                updated_at=self._clock.now(),
                revision=job.revision + 1,
                summary=summary,
                usage=job.usage if usage is None else usage,
                data=dict(data or {}),
            )
        )

    def _record(self, job: HostJob) -> None:
        self._jobs[job.attempt_id] = job
        self._changed.append(job)
