"""impetus's executor inside ARE: the jobs impetus dispatches, finished from what
the agent sees.

impetus talks to a harness through its ``Host`` interface. Here each job is one
of the Gaia2 pack's skills (``pack.py``):

- **await_event**: finishes when a notification the agent receives shows the
  awaited event has happened (judged by the same model, ``match``), and fails if
  none does by ``AWAIT_LIMIT``;
- **await_time**: finishes when simulated time reaches its time;
- **do_task**: runs while the agent works, and finishes when the agent ends its
  turn by messaging the user.

Time is ARE's simulated time, passed in by the controller on every update.
"""

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime

from impetus.plugin import AttemptId, Brief, HostJob, JobId, JobStatus
from impetus_are.pack import AWAIT_EVENT, AWAIT_TIME, DO_TASK

AWAIT_LIMIT = 3600.0
"""Seconds of simulated time an awaited event may take before impetus gives up
on it and lets the agent proceed without it. Declared here, not tuned."""

END_OF_TURN = "AgentUserInterface__send_message_to_user"

Matcher = Callable[[str, str], bool]
"""``(awaited event, notification) -> whether the notification shows it happened``."""


def at(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, tz=UTC)


@dataclass
class Job:
    brief: Brief
    job: HostJob
    started: float
    awaited: str = ""
    """For ``await_event``: the event; for ``await_time``: empty."""
    until: float | None = None
    """For ``await_time``: when it is due."""


@dataclass
class AREHost:
    """The ``Host`` impetus dispatches to, driven by what the agent has seen."""

    match: Matcher
    now: float = 0.0
    jobs: dict[AttemptId, Job] = field(default_factory=dict)
    _changed: list[HostJob] = field(default_factory=list)
    arrived: list[str] = field(default_factory=list)
    """Notifications that finished an await, in order, for the controller's note."""
    gave_up: list[str] = field(default_factory=list)
    """Awaited events that did not happen within ``AWAIT_LIMIT``."""

    # -- the Host interface --------------------------------------------------

    def submit(self, brief: Brief) -> JobId:
        if brief.attempt_id in self.jobs:
            return self.jobs[brief.attempt_id].job.job_id  # one job per attempt
        job_id = JobId(f"are-{len(self.jobs) + 1}")
        job = HostJob(
            job_id=job_id,
            attempt_id=brief.attempt_id,
            goal_id=brief.goal_id,
            status=JobStatus.RUNNING,
            submitted_at=at(self.now),
            updated_at=at(self.now),
        )
        awaited = brief.target_outcome.removeprefix("wait for: ")
        until = None
        if brief.capability == AWAIT_TIME:
            until = float(brief.target_outcome.removeprefix("wait until "))
            awaited = ""
        self.jobs[brief.attempt_id] = Job(brief, job, self.now, awaited, until)
        self._changed.append(job)
        return job_id

    def lookup(self, attempt_id: AttemptId) -> HostJob | None:
        found = self.jobs.get(attempt_id)
        return found.job if found else None

    def updates(self) -> list[HostJob]:
        changed, self._changed = self._changed, []
        return changed

    def cancel(self, attempt_id: AttemptId, reason: str) -> bool:
        found = self.jobs.get(attempt_id)
        if found is None or found.job.status.is_finished:
            return False
        self._finish(found, JobStatus.CANCELLED, reason)
        return True

    # -- driven by the controller --------------------------------------------

    def running(self, capability: str) -> list[Job]:
        return [
            j
            for j in self.jobs.values()
            if j.brief.capability == capability and not j.job.status.is_finished
        ]

    def observe(self, now: float, notifications: list[str], tool_calls: tuple[str, ...]) -> None:
        """Bring jobs up to date with the time and what the agent has just seen."""
        self.now = now
        for job in self.running(AWAIT_EVENT):
            hit = next((n for n in notifications if self.match(job.awaited, n)), None)
            if hit is not None:
                self.arrived.append(hit)
                self._finish(job, JobStatus.SUCCEEDED, hit, {"arrived": hit})
            elif now - job.started >= AWAIT_LIMIT:
                self.gave_up.append(job.awaited)
                self._finish(job, JobStatus.FAILED, f"{job.awaited}: did not happen in time")
        for job in self.running(AWAIT_TIME):
            if job.until is not None and now >= job.until:
                self._finish(job, JobStatus.SUCCEEDED, f"it is {at(now):%Y-%m-%d %H:%M:%S}")
        if tool_calls and tool_calls[-1] == END_OF_TURN:
            for job in self.running(DO_TASK):
                self._finish(job, JobStatus.SUCCEEDED, "the agent finished its turn")

    def next_due(self) -> float | None:
        """The soonest time an await should be looked at again, if any."""
        times = [j.until for j in self.running(AWAIT_TIME) if j.until is not None]
        times += [j.started + AWAIT_LIMIT for j in self.running(AWAIT_EVENT)]
        return min(times) if times else None

    def _finish(
        self, job: Job, status: JobStatus, summary: str, data: dict[str, object] | None = None
    ) -> None:
        job.job = replace(
            job.job,
            status=status,
            updated_at=at(self.now),
            revision=job.job.revision + 1,
            summary=summary,
            data=data or {},
        )
        self._changed.append(job.job)
