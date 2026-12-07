"""The systems under evaluation share this interface.

A system takes inputs, is ticked to collect results and start work, can crash
and restart, and in the end reports what it delivered. ``applied`` lists each
attempt result the system took in, and when, for measuring time to resume.

``ImpetusSystem`` is the agent as configured. Given a ``selection``, it runs
another goal-selection policy on exactly the same execution: the same
admission (permissions, budget after reservations), concurrency (a goal waiting
on its own job frees the foreground), and exactly-once dispatch with
reconciliation after a crash. ``on_shared_executor`` makes such a system, so
policies can be compared on goal selection alone.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol

from impetus.arbiter.selection import Selection
from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import AttemptId, DecisionId, GoalId, ObjectiveId
from impetus.core.protocols import Embedder, ModelClient
from impetus.core.records import ConclusionKind, DecisionAction, Objective
from impetus.core.snapshot import Snapshot
from impetus.eval.cluster import Environment
from impetus.events.adapter import RawInput
from impetus.events.sources.interpretation import is_interpretation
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
    interpretations: list[list[dict[str, object]]] = field(default_factory=list)
    """The findings each recorded interpretation made, as plain data."""
    exclusions: set[str] = field(default_factory=set)
    """Why work was left out: each excluded alternative's first reason."""
    findings: list[str] = field(default_factory=list)
    """What each finished job reported: its claims and the facts in their data."""
    dispatches: list[tuple[datetime, GoalId | None, str]] = field(default_factory=list)
    """When work was started or resumed, the goal, and the recorded rationale;
    a switch's rationale says what was suspended and why."""

    def found(self, outcome: object) -> None:
        """Record what a final outcome reported."""
        for evidence in getattr(outcome, "evidence", ()):
            data = dict(evidence.data)
            self.findings.append(evidence.claim + (f" {data}" if data else ""))


class System(Protocol):
    name: str
    activity: Activity

    def start(self) -> None: ...

    def handle(self, raw: RawInput) -> None: ...

    def tick(self) -> None: ...

    def crash(self) -> None: ...

    def idle(self) -> bool: ...

    def next_wakeup(self) -> datetime | None: ...

    def delivery(self) -> Delivery:
        """What was delivered, for a run with one objective."""
        ...

    def deliveries(self) -> Mapping[ObjectiveId, Delivery]:
        """What was delivered for each objective."""
        ...

    def owners(self) -> Mapping[GoalId, ObjectiveId]:
        """The objective each goal served, to attribute the jobs that ran."""
        ...

    def spent(self) -> Usage:
        """What the system's own accounting says it spent, over every objective."""
        ...


class ImpetusSystem:
    """The agent as configured, on a SQLite file that survives crashes.

    ``selection`` replaces impetus's goal-selection rules, and ``name`` the name
    it is reported under; everything else is the same.
    """

    def __init__(
        self,
        config: Config,
        clock: ManualClock,
        cluster: Environment,
        path: Path,
        *,
        model: ModelClient | None = None,
        embedder: Embedder | None = None,
        selection: Selection | None = None,
        name: str = "impetus",
    ) -> None:
        self.name = name
        self._selection = selection
        self._config = config
        self._clock = clock
        self._cluster = cluster
        self._path = path
        self._model = model
        self._embedder = embedder
        self._store: SQLiteGoalStore | None = None
        self._runtime: Runtime | None = None
        self.activity = Activity()

    @property
    def runtime(self) -> Runtime:
        assert self._runtime is not None, "the system is down"
        return self._runtime

    def start(self) -> None:
        self._store = SQLiteGoalStore(self._path, clock=self._clock)
        goals = _Numbered("goal", self._store.snapshot().goals)
        decisions = _Numbered("dec", [d.id for d in self._store.decisions()])
        self._runtime = build(
            self._config,
            clock=self._clock,
            store=self._store,
            executor=self._cluster.executor,
            model=self._model,
            embedder=self._embedder,
            new_goal_id=lambda: GoalId(goals.next()),
            new_decision_id=lambda: DecisionId(decisions.next()),
            selection=self._selection,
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
        [delivery] = self.deliveries().values()
        return delivery

    def deliveries(self) -> dict[ObjectiveId, Delivery]:
        snapshot = self.runtime.store.snapshot()
        return {o.id: self._delivered(o, snapshot) for o in snapshot.objectives.values()}

    def owners(self) -> dict[GoalId, ObjectiveId]:
        return {g.id: g.objective_id for g in self.runtime.store.snapshot().goals.values()}

    def _delivered(self, objective: Objective, snapshot: Snapshot) -> Delivery:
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
        total = Usage()
        for objective in self.runtime.store.snapshot().objectives.values():
            total = total + objective.budget.spent
        return total

    def _record(self, steps: list[Step]) -> None:
        for step in steps:
            outcome = step.event.outcome
            if outcome is not None and outcome.is_final and not step.duplicate:
                self.activity.applied.append((self._clock.now(), outcome.attempt_id))
                self.activity.found(outcome)
            self.activity.decisions += len(step.decisions)
            if is_interpretation(step.event) and not step.duplicate:
                data = step.event.payload.get("data", {})
                findings = data.get("findings", ()) if isinstance(data, Mapping) else ()
                if isinstance(findings, list | tuple):
                    self.activity.interpretations.append([_plain(f) for f in findings])
            for decision in step.decisions:
                if decision.action is DecisionAction.DISPATCH:
                    self.activity.dispatches.append(
                        (decision.decided_at, decision.goal_id, decision.rationale)
                    )
                self.activity.exclusions.update(
                    a.reason.split("; ")[0] for a in decision.alternatives if not a.eligible
                )


def on_shared_executor(
    name: str, selection: Selection
) -> Callable[[Config, ManualClock, Environment, Path], ImpetusSystem]:
    """A system that selects goals with ``selection`` and executes exactly as
    impetus does, reported as ``name``."""

    def make(config: Config, clock: ManualClock, cluster: Environment, path: Path) -> ImpetusSystem:
        return ImpetusSystem(config, clock, cluster, path, selection=selection, name=name)

    return make


class _Numbered:
    """Reproducible IDs (``goal_1``, ``goal_2``, ...) that continue after the
    highest already in the store, so a restart never reuses one. Random IDs
    would leak into prompts (a resume note, an earlier attempt's result) and
    make recorded model replies impossible to replay."""

    def __init__(self, prefix: str, existing: Iterable[str]) -> None:
        self._prefix = prefix
        numbers = [
            int(i.removeprefix(f"{prefix}_"))
            for i in existing
            if i.startswith(f"{prefix}_") and i.removeprefix(f"{prefix}_").isdigit()
        ]
        self._n = max(numbers, default=0)

    def next(self) -> str:
        self._n += 1
        return f"{self._prefix}_{self._n}"


def _plain(value: object) -> dict[str, object]:
    """A recorded finding as ordinary dicts and lists."""

    def thaw(v: object) -> object:
        if isinstance(v, Mapping):
            return {str(k): thaw(x) for k, x in v.items()}
        if isinstance(v, list | tuple):
            return [thaw(x) for x in v]
        return v

    plain = thaw(value)
    return plain if isinstance(plain, dict) else {}
