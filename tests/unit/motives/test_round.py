"""Motives see only read-only state, and a faulty motive can't spoil a round."""

from collections.abc import Callable, Sequence
from dataclasses import FrozenInstanceError

import pytest

from impetus.core.budget import Usage
from impetus.core.ids import EventId, GoalId, ObjectiveId
from impetus.core.lifecycle import GoalState
from impetus.core.records import Event, EventKind, Proposal, Provenance
from impetus.core.snapshot import Snapshot
from impetus.motives.registry import MotiveFailure, MotiveRegistry
from tests.factories import NOW, evidence, goal, proposal, snapshot

EVENT = Event(
    id=EventId("evt_1"),
    kind=EventKind.OBSERVATION,
    occurred_at=NOW,
    provenance=Provenance(source="test", received_at=NOW),
    payload={"claim": "x"},
)
GOAL = goal("g", GoalState.READY, evidence=(evidence("runs", data={"runs": ["A"]}),))


class FnMotive:
    subscriptions = frozenset({EventKind.OBSERVATION})

    def __init__(self, name: str, fn: Callable[[Snapshot], Sequence[object]]) -> None:
        self.name = name
        self._fn = fn

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        return self._fn(snapshot)  # type: ignore[return-value]


def by(name: str, outcome: str = "validate runs", **overrides: object) -> Proposal:
    return proposal(outcome, proposed_by=name, **overrides)


# ------------------------------------------------------------- read-only state

MUTATIONS: dict[str, Callable[[Snapshot], object]] = {
    "replace the goals": lambda s: setattr(s, "_goals", {}),
    "add a goal": lambda s: s.goals.__setitem__(GoalId("new"), GOAL),  # type: ignore[index]
    "change a goal": lambda s: setattr(s.goal(GoalId("g")), "state", GoalState.ACTIVE),
    "change evidence": lambda s: setattr(s.goal(GoalId("g")).evidence[0], "claim", "forged"),
    "change nested data": lambda s: s.goal(GoalId("g")).evidence[0].data["runs"].append("B"),  # type: ignore[attr-defined]
    "change a budget": lambda s: setattr(next(iter(s.objectives.values())), "priority", 9),
    "change usage": lambda s: setattr(s.goal(GoalId("g")).estimated_cost, "_amounts", {}),
}


@pytest.mark.parametrize("mutate", MUTATIONS.values(), ids=MUTATIONS.keys())
def test_motives_cannot_change_the_snapshot(mutate: Callable[[Snapshot], object]) -> None:
    snap = snapshot(GOAL)

    def tamper(s: Snapshot) -> Sequence[object]:
        mutate(s)
        return []

    result = MotiveRegistry([FnMotive("tamper", tamper)]).propose(EVENT, snap)
    [failure] = result.failures
    assert failure.motive == "tamper"
    assert failure.reason.split(":")[0] in {
        "AttributeError",
        "TypeError",
        FrozenInstanceError.__name__,
    }
    assert snap.goal(GoalId("g")) == GOAL
    assert snap.goal(GoalId("g")).evidence[0].data["runs"] == ("A",)


# ---------------------------------------------------------------------- rounds


def test_round_merges_proposals_from_every_subscribed_motive() -> None:
    registry = MotiveRegistry(
        [
            FnMotive("a", lambda s: [by("a", evidence=(evidence("one"),))]),
            FnMotive("b", lambda s: [by("b", evidence=(evidence("two"),)), by("b", "search")]),
        ]
    )
    result = registry.propose(EVENT, snapshot())
    assert result.failures == ()
    first, second = result.proposals
    assert first.proposed_by == "a, b"
    assert [e.claim for e in first.evidence] == ["one", "two"]
    assert second.target_outcome == "search"


def test_unsubscribed_motives_are_not_asked() -> None:
    def explode(_: Snapshot) -> Sequence[object]:
        raise AssertionError("should not be called")

    motive = FnMotive("timer_only", explode)
    motive.subscriptions = frozenset({EventKind.TIMER})
    assert MotiveRegistry([motive]).propose(EVENT, snapshot()).proposals == ()


def test_failing_motive_does_not_stop_the_others() -> None:
    def crash(_: Snapshot) -> Sequence[object]:
        raise RuntimeError("model timed out")

    registry = MotiveRegistry([FnMotive("a_crashes", crash), FnMotive("b", lambda s: [by("b")])])
    result = registry.propose(EVENT, snapshot())
    assert [p.proposed_by for p in result.proposals] == ["b"]
    assert result.failures == (MotiveFailure("a_crashes", "RuntimeError: model timed out"),)


@pytest.mark.parametrize(
    ("made", "reason"),
    [
        ("not a proposal", "returned str, not a Proposal"),
        (by("someone_else"), "claims to be by someone_else"),
        (by("m", objective_id=ObjectiveId("obj_missing")), "names unknown obj_missing"),
    ],
)
def test_invalid_proposals_are_rejected(made: object, reason: str) -> None:
    registry = MotiveRegistry([FnMotive("m", lambda s: [made, by("m", "keep me")])])
    result = registry.propose(EVENT, snapshot())
    assert [p.target_outcome for p in result.proposals] == ["keep me"]
    [failure] = result.failures
    assert reason in failure.reason


def test_proposal_costs_are_preserved() -> None:
    registry = MotiveRegistry(
        [FnMotive("m", lambda s: [by("m", estimated_cost=Usage(gpu_hours=2))])]
    )
    [p] = registry.propose(EVENT, snapshot()).proposals
    assert p.estimated_cost == Usage(gpu_hours=2)
