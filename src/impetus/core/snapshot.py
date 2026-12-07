"""A consistent, read-only view of objectives and goals for one decision."""

from collections.abc import Iterable, Mapping
from datetime import datetime
from types import MappingProxyType

from impetus.core.ids import DedupKey, GoalId, JobId, ObjectiveId
from impetus.core.lifecycle import OPEN_STATES, GoalState
from impetus.core.records import Goal, Objective


class SnapshotError(ValueError):
    """Raised when the records passed to a snapshot are inconsistent."""


class Snapshot:
    """Objectives and goals as of ``taken_at``.

    Construction validates cross-record invariants:

    - IDs are unique and every goal's objective and dependencies are present;
    - at most one goal is Active (one foreground goal);
    - at most one open goal exists per deduplication key;
    - no external job is outstanding on two goals;
    - every goal with a recorded start is in the snapshot, and its start is
      timezone-aware.

    ``started`` records when a goal's current attempt was dispatched, for the
    active goal (the stores fill it from its dispatch request), so how far its
    work has got can be judged from the snapshot alone.
    """

    __slots__ = ("_by_dedup_key", "_goals", "_jobs", "_objectives", "_started", "taken_at")

    taken_at: datetime
    _objectives: Mapping[ObjectiveId, Objective]
    _goals: Mapping[GoalId, Goal]
    _by_dedup_key: Mapping[DedupKey, GoalId]
    _jobs: Mapping[JobId, GoalId]
    _started: Mapping[GoalId, datetime]

    def __init__(
        self,
        *,
        taken_at: datetime,
        objectives: Iterable[Objective],
        goals: Iterable[Goal],
        started: Mapping[GoalId, datetime] | None = None,
    ) -> None:
        if taken_at.tzinfo is None:
            raise SnapshotError("taken_at must be timezone-aware")
        objective_map: dict[ObjectiveId, Objective] = {}
        for objective in objectives:
            if objective_map.setdefault(objective.id, objective) is not objective:
                raise SnapshotError(f"duplicate objective id {objective.id}")
        goal_map: dict[GoalId, Goal] = {}
        for goal in goals:
            if goal_map.setdefault(goal.id, goal) is not goal:
                raise SnapshotError(f"duplicate goal id {goal.id}")
        by_key: dict[DedupKey, GoalId] = {}
        jobs: dict[JobId, GoalId] = {}
        active: list[GoalId] = []

        for goal in goal_map.values():
            if goal.objective_id not in objective_map:
                raise SnapshotError(f"goal {goal.id} references unknown {goal.objective_id}")
            if missing := goal.dependencies - goal_map.keys():
                raise SnapshotError(f"goal {goal.id} depends on unknown {sorted(missing)}")
            if goal.state is GoalState.ACTIVE:
                active.append(goal.id)
            if (
                goal.state in OPEN_STATES
                and (other := by_key.setdefault(goal.dedup_key, goal.id)) != goal.id
            ):
                raise SnapshotError(f"goals {other} and {goal.id} share a dedup key")
            for job in goal.outstanding_jobs:
                if (owner := jobs.setdefault(job, goal.id)) != goal.id:
                    raise SnapshotError(f"job {job} is outstanding on {owner} and {goal.id}")

        if len(active) > 1:
            raise SnapshotError(f"more than one active goal: {sorted(active)}")
        starts = dict(started or {})
        if unknown := starts.keys() - goal_map.keys():
            raise SnapshotError(f"start recorded for unknown goals {sorted(unknown)}")
        if any(at.tzinfo is None for at in starts.values()):
            raise SnapshotError("attempt starts must be timezone-aware")

        set_ = object.__setattr__
        set_(self, "taken_at", taken_at)
        set_(self, "_objectives", MappingProxyType(objective_map))
        set_(self, "_goals", MappingProxyType(goal_map))
        set_(self, "_by_dedup_key", MappingProxyType(by_key))
        set_(self, "_jobs", MappingProxyType(jobs))
        set_(self, "_started", MappingProxyType(starts))

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("Snapshot is immutable")

    # -------------------------------------------------------------- lookups

    @property
    def objectives(self) -> Mapping[ObjectiveId, Objective]:
        return self._objectives

    @property
    def goals(self) -> Mapping[GoalId, Goal]:
        return self._goals

    @property
    def started(self) -> Mapping[GoalId, datetime]:
        """When each goal's current attempt was dispatched, where recorded."""
        return self._started

    def started_at(self, goal_id: GoalId) -> datetime | None:
        """When ``goal_id``'s current attempt was dispatched, if recorded."""
        return self._started.get(goal_id)

    def objective(self, objective_id: ObjectiveId) -> Objective:
        return self._objectives[objective_id]

    def goal(self, goal_id: GoalId) -> Goal:
        return self._goals[goal_id]

    def open_goal_for(self, key: DedupKey) -> Goal | None:
        """The open goal with this deduplication key, if any."""
        goal_id = self._by_dedup_key.get(key)
        return None if goal_id is None else self._goals[goal_id]

    def goal_for_job(self, job_id: JobId) -> Goal | None:
        """The goal on which ``job_id`` is outstanding, if any."""
        goal_id = self._jobs.get(job_id)
        return None if goal_id is None else self._goals[goal_id]

    # -------------------------------------------------------------- queries

    @property
    def active_goal(self) -> Goal | None:
        return next((g for g in self._goals.values() if g.state is GoalState.ACTIVE), None)

    def goals_in(self, *states: GoalState) -> tuple[Goal, ...]:
        wanted = frozenset(states)
        return tuple(g for g in self._goals.values() if g.state in wanted)

    def open_goals(self) -> tuple[Goal, ...]:
        return self.goals_in(*OPEN_STATES)

    def goals_for(self, objective_id: ObjectiveId) -> tuple[Goal, ...]:
        return tuple(g for g in self._goals.values() if g.objective_id == objective_id)

    def dependents_of(self, goal_id: GoalId) -> tuple[Goal, ...]:
        """Goals that list ``goal_id`` as a dependency."""
        return tuple(g for g in self._goals.values() if goal_id in g.dependencies)

    def dependencies_satisfied(self, goal_id: GoalId) -> bool:
        return all(
            self._goals[dep].state is GoalState.SATISFIED
            for dep in self._goals[goal_id].dependencies
        )
