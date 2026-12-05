"""A simulated cluster that remembers every job it ran.

It outlives the agent process: a system that crashes and restarts talks to the
same cluster, whose jobs keep running meanwhile. Every job started is recorded,
so duplicate and unnecessary executions are counted from what actually ran,
not from what a system believes it ran.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Protocol

from impetus.core.budget import Usage
from impetus.core.ids import AttemptId, GoalId
from impetus.core.protocols import Clock
from impetus.core.records import Goal
from impetus.execution.executor import Executor
from impetus.execution.simulated import JobSpec, SimulatedExecutor

type Script = Callable[[str], JobSpec]
"""How the cluster handles work, by the outcome it pursues."""


class Environment(Protocol):
    """Where the work happens: the scripted cluster, or an LLM agent's workshop."""

    @property
    def executor(self) -> Executor: ...

    @property
    def executions(self) -> list["Execution"]: ...

    def next_report_at(self) -> datetime | None: ...


@dataclass(frozen=True, slots=True)
class Execution:
    attempt_id: AttemptId
    goal_id: GoalId
    outcome: str
    started_at: datetime
    usage: Usage


class Cluster:
    """The scripted cluster.

    Paused foreground work resumes from where it stopped, plus a re-ramp of
    ``resume_latency`` and ``resume_usage``. Each execution's usage is what its
    job actually cost: part of it for a job that was stopped, what remained
    (plus the re-ramp) for one that resumed paused work.
    """

    def __init__(
        self,
        clock: Clock,
        script: Script,
        *,
        resume_latency: timedelta = timedelta(0),
        resume_usage: Usage | None = None,
    ) -> None:
        self._clock = clock
        self._script = script
        self._started: list[Execution] = []
        self.executor = SimulatedExecutor(
            clock,
            self._spec,
            name="cluster",
            resume_latency=resume_latency,
            resume_usage=resume_usage,
        )

    @property
    def stopped(self) -> dict[AttemptId, datetime]:
        """When each attempt stopped before finishing was stopped."""
        return dict(self.executor.stopped_at)

    @property
    def executions(self) -> list[Execution]:
        """Every job started, with what it actually cost."""
        return [
            replace(e, usage=self.executor.usage(e.attempt_id) or e.usage) for e in self._started
        ]

    def _spec(self, goal: Goal, attempt_id: AttemptId) -> JobSpec:
        spec = self._script(goal.target_outcome)
        self._started.append(
            Execution(attempt_id, goal.id, goal.target_outcome, self._clock.now(), spec.usage)
        )
        return spec

    def outcome_of(self, attempt_id: AttemptId) -> str | None:
        return next((e.outcome for e in self.executions if e.attempt_id == attempt_id), None)

    def next_report_at(self) -> datetime | None:
        return self.executor.next_report_at()

    @property
    def used(self) -> Usage:
        """Everything the cluster's jobs cost, wasted runs included."""
        total = Usage()
        for execution in self.executions:
            total = total + execution.usage
        return total
