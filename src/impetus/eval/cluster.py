"""A simulated cluster that remembers every job it ran.

It outlives the agent process: a system that crashes and restarts talks to the
same cluster, whose jobs keep running meanwhile. Every job started is recorded,
so duplicate and unnecessary executions are counted from what actually ran,
not from what a system believes it ran.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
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
    def __init__(self, clock: Clock, script: Script) -> None:
        self._clock = clock
        self._script = script
        self.executions: list[Execution] = []
        self.executor = SimulatedExecutor(clock, self._spec, name="cluster")

    def _spec(self, goal: Goal, attempt_id: AttemptId) -> JobSpec:
        spec = self._script(goal.target_outcome)
        self.executions.append(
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
