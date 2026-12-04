"""The two systems under evaluation share this interface.

A system takes inputs, is ticked to collect results and start work, can crash
and restart, and in the end reports what it delivered. ``applied`` lists each
attempt result the system took in, and when, for measuring time to resume.
"""

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol

from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import AttemptId
from impetus.core.records import ConclusionKind
from impetus.eval.cluster import Cluster
from impetus.events.adapter import RawInput
from impetus.runtime.build import Runtime, build
from impetus.runtime.config import Config
from impetus.runtime.loop import Step
from impetus.runtime.runner import Runner
from impetus.store.sqlite.store import SQLiteGoalStore


@dataclass(frozen=True, slots=True)
class Delivery:
    kind: str
    """``delivered``, ``partial``, ``expired``, or ``none``."""
    at: datetime | None = None
    checks_pass: bool = False
    """Whether the objective's own checks passed on what was delivered."""
    unresolved: tuple[str, ...] = ()


@dataclass
class Activity:
    applied: list[tuple[datetime, AttemptId]] = field(default_factory=list)
    decisions: int = 0


class System(Protocol):
    name: str
    activity: Activity

    def start(self) -> None: ...

    def handle(self, raw: RawInput) -> None: ...

    def tick(self) -> None: ...

    def crash(self) -> None: ...

    def idle(self) -> bool: ...

    def next_wakeup(self) -> datetime | None: ...

    def delivery(self) -> Delivery: ...

    def spent(self) -> Usage:
        """What the system's own accounting says it spent."""
        ...


class ImpetusSystem:
    """The agent as configured, on a SQLite file that survives crashes."""

    name = "impetus"

    def __init__(self, config: Config, clock: ManualClock, cluster: Cluster, path: Path) -> None:
        self._config = config
        self._clock = clock
        self._cluster = cluster
        self._path = path
        self._store: SQLiteGoalStore | None = None
        self._runtime: Runtime | None = None
        self.activity = Activity()

    @property
    def runtime(self) -> Runtime:
        assert self._runtime is not None, "the system is down"
        return self._runtime

    def start(self) -> None:
        self._store = SQLiteGoalStore(self._path, clock=self._clock)
        self._runtime = build(
            self._config, clock=self._clock, store=self._store, executor=self._cluster.executor
        )
        _, steps = self.runtime.agent.start()
        self._record(steps)

    def handle(self, raw: RawInput) -> None:
        self._record(self.runtime.agent.handle(raw))

    def tick(self) -> None:
        self.runtime.agent.send()
        self._record(self.runtime.agent.tick())

    def crash(self) -> None:
        if self._store is not None:
            self._store.close()
        self._store = self._runtime = None

    def idle(self) -> bool:
        return Runner(self.runtime).idle()

    def next_wakeup(self) -> datetime | None:
        return self.runtime.agent.next_timer()

    def delivery(self) -> Delivery:
        snapshot = self.runtime.store.snapshot()
        [objective] = snapshot.objectives.values()
        domain = self.runtime.domain
        check = domain.delivery if domain else None
        passes = check is not None and check.ready(objective, snapshot) is not None
        conclusion = objective.conclusion
        if conclusion is None:
            return Delivery("none", checks_pass=passes)
        kind = {
            ConclusionKind.DELIVERED: "delivered",
            ConclusionKind.PARTIAL: "partial",
            ConclusionKind.EXPIRED: "expired",
            ConclusionKind.CANCELLED: "cancelled",
        }[conclusion.kind]
        return Delivery(kind, conclusion.at, passes, conclusion.unresolved)

    def spent(self) -> Usage:
        [objective] = self.runtime.store.snapshot().objectives.values()
        return objective.budget.spent

    def _record(self, steps: list[Step]) -> None:
        for step in steps:
            outcome = step.event.outcome
            if outcome is not None and outcome.is_final and not step.duplicate:
                self.activity.applied.append((self._clock.now(), outcome.attempt_id))
            self.activity.decisions += len(step.decisions)
