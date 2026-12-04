"""Minimal implementations prove the protocols are implementable and checkable."""

from collections.abc import Sequence
from datetime import datetime

import pytest

from impetus.core.budget import Allowance, Usage
from impetus.core.ids import AttemptId, DecisionId, EventId, GoalId
from impetus.core.protocols import (
    Arbiter,
    CapabilityRegistry,
    Clock,
    GoalStore,
    Motive,
    PlannerAdapter,
)
from impetus.core.records import (
    Capability,
    CapabilityKind,
    Decision,
    DecisionAction,
    Event,
    EventKind,
    Goal,
    Objective,
    Proposal,
    Provenance,
)
from impetus.core.snapshot import Snapshot
from tests.factories import NOW, goal, objective, proposal


class FixedClock:
    def now(self) -> datetime:
        return NOW


class EchoMotive:
    name = "echo"
    subscriptions = frozenset({EventKind.OBSERVATION})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        return [proposal(f"respond to {event.id}")]


class DictRegistry:
    def __init__(self, *capabilities: Capability) -> None:
        self._caps = {c.name: c for c in capabilities}

    def get(self, name: str) -> Capability | None:
        return self._caps.get(name)

    def available(self) -> Sequence[Capability]:
        return list(self._caps.values())


class WaitArbiter:
    def decide(
        self,
        trigger: Event,
        snapshot: Snapshot,
        proposals: Sequence[Proposal],
        capabilities: CapabilityRegistry,
    ) -> Decision:
        return Decision(
            id=DecisionId("dec_1"),
            trigger=trigger.id,
            action=DecisionAction.WAIT,
            rationale="nothing to do",
            decided_at=snapshot.taken_at,
            budgets={o.id: o.budget for o in snapshot.objectives.values()},
        )


class RecordingPlanner:
    def __init__(self) -> None:
        self.dispatched: list[AttemptId] = []

    def dispatch(self, goal: Goal, allowance: Allowance, attempt_id: AttemptId) -> None:
        self.dispatched.append(attempt_id)


class MemoryStore:
    def __init__(self) -> None:
        self.objectives: dict[str, Objective] = {}
        self.goals: dict[str, Goal] = {}
        self.decisions: list[Decision] = []
        self.processed: set[EventId] = set()

    def snapshot(self) -> Snapshot:
        return Snapshot(
            taken_at=NOW, objectives=self.objectives.values(), goals=self.goals.values()
        )

    def save_objective(self, objective: Objective) -> None:
        self.objectives[objective.id] = objective

    def save_goal(self, goal: Goal) -> None:
        self.goals[goal.id] = goal

    def record_decision(self, decision: Decision) -> None:
        self.decisions.append(decision)

    def mark_processed(self, event_id: EventId) -> bool:
        if event_id in self.processed:
            return False
        self.processed.add(event_id)
        return True


# Static conformance: mypy fails here if an implementation drifts from its protocol.
_clock: Clock = FixedClock()
_motive: Motive = EchoMotive()
_registry: CapabilityRegistry = DictRegistry()
_arbiter: Arbiter = WaitArbiter()
_planner: PlannerAdapter = RecordingPlanner()
_store: GoalStore = MemoryStore()


@pytest.mark.parametrize(
    ("instance", "protocol"),
    [
        (_clock, Clock),
        (_motive, Motive),
        (_registry, CapabilityRegistry),
        (_arbiter, Arbiter),
        (_planner, PlannerAdapter),
        (_store, GoalStore),
    ],
)
def test_runtime_checkable(instance: object, protocol: type) -> None:
    assert isinstance(instance, protocol)


def test_incomplete_implementation_is_rejected() -> None:
    class NoPropose:
        name = "broken"
        subscriptions = frozenset[EventKind]()

    assert not isinstance(NoPropose(), Motive)


def test_protocols_compose_into_one_decision_cycle() -> None:
    store = MemoryStore()
    store.save_objective(objective())
    store.save_goal(goal("goal_a"))
    event = Event(
        id=EventId("evt_1"),
        kind=EventKind.OBSERVATION,
        occurred_at=NOW,
        provenance=Provenance(source="test", received_at=NOW),
    )
    assert store.mark_processed(event.id)
    assert not store.mark_processed(event.id)

    snapshot = store.snapshot()
    motive = EchoMotive()
    proposals = motive.propose(event, snapshot) if event.kind in motive.subscriptions else []
    registry = DictRegistry(
        Capability(
            name="validate",
            kind=CapabilityKind.FUNCTION,
            description="validate runs",
            estimated_cost=Usage(gpu_hours=1),
        )
    )
    decision = WaitArbiter().decide(event, snapshot, proposals, registry)
    store.record_decision(decision)

    planner = RecordingPlanner()
    planner.dispatch(
        snapshot.goal(GoalId("goal_a")),
        Allowance(goal_id=GoalId("goal_a"), amount=Usage(gpu_hours=1)),
        AttemptId("goal_a/attempt-1"),
    )

    assert len(proposals) == 1
    assert store.decisions == [decision]
    assert decision.action is DecisionAction.WAIT
    assert planner.dispatched == [AttemptId("goal_a/attempt-1")]
