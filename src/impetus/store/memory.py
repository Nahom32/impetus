"""In-memory GoalStore, for tests and simulations.

A transaction works on a shallow copy of the store's state. Records are
immutable, so copying the dictionaries is enough to isolate it; committing
swaps the copy in, and rolling back discards it.
"""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace

from impetus.core.clock import SystemClock
from impetus.core.ids import AttemptId, DecisionId, EventId, GoalId, ObjectiveId, SnapshotId
from impetus.core.protocols import Clock, StoreError
from impetus.core.records import Decision, DispatchRequest, Event, Goal, Objective
from impetus.core.snapshot import Snapshot
from impetus.store import codec
from impetus.store.base import (
    check_decision_references,
    check_dispatch_references,
    check_goal_references,
    check_goal_transition,
    check_goal_uniqueness,
    check_new_dispatch,
)


@dataclass(slots=True)
class _State:
    objectives: dict[ObjectiveId, Objective] = field(default_factory=dict)
    goals: dict[GoalId, Goal] = field(default_factory=dict)
    events: dict[EventId, Event] = field(default_factory=dict)
    decisions: dict[DecisionId, Decision] = field(default_factory=dict)
    dispatches: dict[AttemptId, DispatchRequest] = field(default_factory=dict)
    snapshots: dict[SnapshotId, Snapshot] = field(default_factory=dict)

    def copy(self) -> "_State":
        return _State(
            dict(self.objectives),
            dict(self.goals),
            dict(self.events),
            dict(self.decisions),
            dict(self.dispatches),
            dict(self.snapshots),
        )

    def snapshot(self, clock: Clock) -> Snapshot:
        return Snapshot(
            taken_at=clock.now(), objectives=self.objectives.values(), goals=self.goals.values()
        )


class MemoryUnitOfWork:
    def __init__(self, state: _State, clock: Clock) -> None:
        self._state = state
        self._clock = clock
        self._open = True

    def _live(self) -> _State:
        if not self._open:
            raise StoreError("this unit of work has ended")
        return self._state

    def close(self) -> None:
        self._open = False

    def snapshot(self) -> Snapshot:
        return self._live().snapshot(self._clock)

    def record_event(self, event: Event) -> bool:
        state = self._live()
        if event.id in state.events:
            return False
        state.events[event.id] = event
        return True

    def outcomes_for(self, attempt_id: AttemptId) -> Sequence[Event]:
        return [
            event
            for event in self._live().events.values()
            if event.outcome is not None and event.outcome.attempt_id == attempt_id
        ]

    def save_objective(self, objective: Objective) -> None:
        self._live().objectives[objective.id] = objective

    def save_goal(self, goal: Goal) -> None:
        state = self._live()
        check_goal_transition(state.goals.get(goal.id), goal)
        check_goal_references(goal, objectives=state.objectives, goals=state.goals)
        check_goal_uniqueness(goal, goals=state.goals)
        state.goals[goal.id] = goal

    def record_snapshot(self, snapshot: Snapshot) -> SnapshotId:
        state = self._live()
        snapshot_id = codec.snapshot_id(codec.encode_snapshot(snapshot))
        state.snapshots.setdefault(snapshot_id, snapshot)
        return snapshot_id

    def record_decision(self, decision: Decision) -> None:
        state = self._live()
        check_decision_references(
            decision,
            decisions=state.decisions,
            goals=state.goals,
            objectives=state.objectives,
            snapshots=state.snapshots,
        )
        state.decisions[decision.id] = decision

    def enqueue_dispatch(self, request: DispatchRequest) -> None:
        state = self._live()
        check_new_dispatch(request, existing=state.dispatches.get(request.attempt_id))
        check_dispatch_references(request, goals=state.goals, decisions=state.decisions)
        state.dispatches[request.attempt_id] = request

    def mark_dispatched(self, attempt_id: AttemptId) -> DispatchRequest:
        state = self._live()
        request = state.dispatches.get(attempt_id)
        if request is None:
            raise StoreError(f"no dispatch request {attempt_id}")
        if not request.is_pending:
            return request
        sent = replace(request, sent_at=self._clock.now())
        state.dispatches[attempt_id] = sent
        return sent


class MemoryGoalStore:
    def __init__(self, *, clock: Clock | None = None) -> None:
        self._clock: Clock = clock or SystemClock()
        self._state = _State()
        self._in_transaction = False

    @contextmanager
    def transaction(self) -> Iterator[MemoryUnitOfWork]:
        if self._in_transaction:
            raise StoreError("transactions cannot be nested")
        self._in_transaction = True
        working = self._state.copy()
        uow = MemoryUnitOfWork(working, self._clock)
        try:
            yield uow
            self._state = working
        finally:
            uow.close()
            self._in_transaction = False

    def _committed(self) -> _State:
        if self._in_transaction:
            raise StoreError("read through the open unit of work instead")
        return self._state

    def snapshot(self) -> Snapshot:
        return self._committed().snapshot(self._clock)

    def pending_dispatches(self) -> Sequence[DispatchRequest]:
        return [r for r in self._committed().dispatches.values() if r.is_pending]

    def dispatch_request(self, attempt_id: AttemptId) -> DispatchRequest | None:
        return self._committed().dispatches.get(attempt_id)

    def has_event(self, event_id: EventId) -> bool:
        return event_id in self._committed().events

    def decisions(self) -> Sequence[Decision]:
        return list(self._committed().decisions.values())

    def load_snapshot(self, snapshot_id: SnapshotId) -> Snapshot | None:
        return self._committed().snapshots.get(snapshot_id)

    def events_for(self, goal_id: GoalId) -> Sequence[Event]:
        return [e for e in self._committed().events.values() if e.goal_id == goal_id]
