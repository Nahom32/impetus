"""A recorded decision replays from the store alone: its trigger, its snapshot at
its own time, and its proposals."""

from dataclasses import replace
from datetime import timedelta

import pytest

from impetus.arbiter.policy import RuleArbiter
from impetus.commitment.manager import CommitmentManager
from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import DecisionId, EventId, GoalId
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import GoalStore
from impetus.core.records import Decision, Event, EventKind, Proposal, Provenance
from impetus.trace import ReplayError, at_decision_time, decide, inputs, replay
from tests.factories import NOW, OBJ, goal, proposal, seed
from tests.unit.arbiter.helpers import registry, skill

SKILLS = registry(skill("validate"), skill("search"))


def trigger(event_id: str = "evt_1") -> Event:
    return Event(
        id=EventId(event_id),
        kind=EventKind.OBSERVATION,
        occurred_at=NOW,
        provenance=Provenance(source="test", received_at=NOW),
        objective_id=OBJ,
        payload={"claim": "two runs finished"},
    )


def arbiter(n: int) -> RuleArbiter:
    return RuleArbiter(
        new_decision_id=lambda: DecisionId(f"dec_{n}"), new_goal_id=lambda: GoalId(f"goal_{n}")
    )


def decided(store: GoalStore, n: int, *proposals_given: Proposal) -> Decision:
    event = trigger(f"evt_{n}")
    with store.transaction() as uow:
        uow.record_event(event)
        decision = decide(uow, arbiter(n), event, list(proposals_given), SKILLS)
        CommitmentManager().apply(uow, decision, list(proposals_given))
    return decision


def essence(decision: Decision, store: GoalStore) -> Decision:
    """The decision without the identifiers a fresh arbiter mints anew."""
    seen = store.load_snapshot(decision.snapshot_id) if decision.snapshot_id else None
    known = seen is not None and decision.goal_id in seen.goals
    return replace(
        decision,
        id=DecisionId("dec"),
        goal_id=decision.goal_id if known else GoalId("new goal"),
        snapshot_id=None,
        proposals=(),
    )


def test_a_decision_that_adopts_new_work_replays_from_the_store(store: GoalStore) -> None:
    seed(
        store,
        goal("ready", GoalState.READY, target_outcome="validate runs"),
        reserved=Usage(),
        deadline=NOW + timedelta(hours=1),
    )
    urgent = proposal("search papers", required_capability="search")
    original = decided(store, 1, urgent)
    [recorded] = store.decisions()

    again = replay(store, recorded, arbiter(99), SKILLS)

    assert essence(again, store) == essence(original, store)
    made = inputs(store, recorded)
    assert made.proposals == (urgent,)
    assert made.trigger == trigger("evt_1")


def test_replay_uses_the_decisions_own_time_not_the_snapshots(
    store: GoalStore, clock: ManualClock
) -> None:
    seed(
        store,
        goal("blocked", GoalState.BLOCKED),
        reserved=Usage(),
        deadline=NOW + timedelta(hours=3),
    )
    first = decided(store, 1)
    clock.advance(timedelta(hours=2))
    second = decided(store, 2)
    assert first.snapshot_id == second.snapshot_id  # same content, stored once
    assert second.snapshot_id is not None
    stored = store.load_snapshot(second.snapshot_id)
    assert stored is not None
    assert stored.taken_at == NOW  # the time it was first recorded

    [_, recorded] = store.decisions()
    again = replay(store, recorded, arbiter(99), SKILLS)
    assert essence(again, store) == essence(second, store)
    assert at_decision_time(stored, recorded).taken_at == NOW + timedelta(hours=2)

    naive = arbiter(99).decide(trigger("evt_2"), stored, (), SKILLS)
    assert essence(naive, store) != essence(second, store)  # two hours off


def test_a_decision_without_its_inputs_cannot_be_replayed(store: GoalStore) -> None:
    seed(store, goal("blocked", GoalState.BLOCKED), reserved=Usage())
    decided(store, 1)
    [recorded] = store.decisions()
    with pytest.raises(ReplayError, match="cites no snapshot"):
        inputs(store, replace(recorded, snapshot_id=None))
    with pytest.raises(ReplayError, match="unrecorded event"):
        inputs(store, replace(recorded, trigger=EventId("evt_missing")))
