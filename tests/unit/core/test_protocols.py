"""Minimal implementations prove the protocols are implementable and checkable.

Store protocols are exercised by the real stores in tests/contract.
"""

from collections.abc import Sequence
from datetime import datetime

import pytest

from impetus.core.budget import Allowance, Usage
from impetus.core.ids import AttemptId, DecisionId, EventId, GoalId
from impetus.core.protocols import (
    Arbiter,
    CapabilityRegistry,
    Clock,
    Interpreter,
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
    Feasibility,
    FeasibilityProblem,
    Goal,
    Infeasibility,
    Interpretation,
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

    def assess(self, candidate: Proposal | Goal, snapshot: Snapshot) -> Feasibility:
        cap = self._caps.get(candidate.required_capability)
        return Feasibility(
            capability=candidate.required_capability,
            estimated_cost=None if cap is None else cap.estimated_cost,
            problems=()
            if cap
            else (
                FeasibilityProblem(kind=Infeasibility.UNKNOWN_CAPABILITY, detail="not registered"),
            ),
        )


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


# Static conformance: mypy fails here if an implementation drifts from its protocol.
_clock: Clock = FixedClock()
_motive: Motive = EchoMotive()
_registry: CapabilityRegistry = DictRegistry()
_arbiter: Arbiter = WaitArbiter()
_planner: PlannerAdapter = RecordingPlanner()


@pytest.mark.parametrize(
    ("instance", "protocol"),
    [
        (_clock, Clock),
        (_motive, Motive),
        (_registry, CapabilityRegistry),
        (_arbiter, Arbiter),
        (_planner, PlannerAdapter),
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
    snapshot = Snapshot(taken_at=NOW, objectives=[objective()], goals=[goal("goal_a")])
    event = Event(
        id=EventId("evt_1"),
        kind=EventKind.OBSERVATION,
        occurred_at=NOW,
        provenance=Provenance(source="test", received_at=NOW),
    )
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

    planner = RecordingPlanner()
    planner.dispatch(
        snapshot.goal(GoalId("goal_a")),
        Allowance(goal_id=GoalId("goal_a"), amount=Usage(gpu_hours=1)),
        AttemptId("goal_a/attempt-1"),
    )

    assert len(proposals) == 1
    assert decision.action is DecisionAction.WAIT
    assert planner.dispatched == [AttemptId("goal_a/attempt-1")]


class KeywordInterpreter:
    name = "keywords"
    version = "1"
    subscriptions = frozenset({EventKind.USER_REQUEST})

    def interpret(self, event: Event, snapshot: Snapshot) -> Interpretation | None:
        return Interpretation(interpreter=self.name, version=self.version)


def test_interpreter_protocol() -> None:
    assert isinstance(KeywordInterpreter(), Interpreter)
    assert not isinstance(object(), Interpreter)
