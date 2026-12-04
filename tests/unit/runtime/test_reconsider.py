"""Which applied events prompt a decision."""

import pytest

from impetus.core.ids import AttemptId, EventId, GoalId, JobId, ObjectiveId
from impetus.core.lifecycle import GoalState
from impetus.core.records import (
    Conclusion,
    ConclusionKind,
    Event,
    EventKind,
    Outcome,
    OutcomeStatus,
    Provenance,
)
from impetus.events.apply import Effects
from impetus.runtime.reconsider import reconsider
from tests.factories import NOW, OBJ, goal, objective, snapshot

G = GoalId("g")
SNAP = snapshot(goal("g", GoalState.BLOCKED))
AID = AttemptId("g/attempt-1")


def event(kind: EventKind, **fields: object) -> Event:
    base: dict[str, object] = {
        "id": EventId("evt"),
        "kind": kind,
        "occurred_at": NOW,
        "provenance": Provenance(source="test", received_at=NOW),
    }
    return Event(**(base | fields))  # type: ignore[arg-type]


def outcome(status: OutcomeStatus) -> Event:
    return event(
        EventKind.OUTCOME,
        outcome=Outcome(goal_id=G, attempt_id=AID, status=status, job_id=JobId("j")),
    )


def observation(**fields: object) -> Event:
    return event(EventKind.OBSERVATION, payload={"claim": "run C finished"}, **fields)


CASES = {
    "user instruction": (
        event(EventKind.USER_REQUEST, payload={"text": "x"}),
        Effects(),
        "user instruction",
    ),
    "cancellation": (event(EventKind.CANCELLATION, objective_id=OBJ), Effects(), "cancellation"),
    "deadline": (event(EventKind.TIMER, payload={"name": "deadline"}), Effects(), "deadline timer"),
    "failure": (outcome(OutcomeStatus.FAILED), Effects(), f"attempt {AID} failed"),
    "success": (outcome(OutcomeStatus.SUCCEEDED), Effects(), f"attempt {AID} succeeded"),
    "cancelled job": (outcome(OutcomeStatus.CANCELLED), Effects(), f"attempt {AID} cancelled"),
    "job started": (
        outcome(OutcomeStatus.PROGRESS),
        Effects(updated=frozenset({G})),
        f"attempt {AID} is running",
    ),
    "repeated progress": (outcome(OutcomeStatus.PROGRESS), Effects(), None),
    "observation that woke a goal": (observation(), Effects(woken=(G,)), "observation woke g"),
    "observation with evidence for a goal": (
        observation(goal_id=G),
        Effects(updated=frozenset({G})),
        "new evidence for g",
    ),
    "observation about an open objective": (
        observation(objective_id=OBJ),
        Effects(),
        f"observation about {OBJ}",
    ),
    "observation about nothing we pursue": (
        observation(objective_id=ObjectiveId("obj_unknown")),
        Effects(),
        None,
    ),
    "unattributed observation": (observation(), Effects(), None),
}


@pytest.mark.parametrize(("ev", "effects", "reason"), CASES.values(), ids=CASES.keys())
def test_reconsider(ev: Event, effects: Effects, reason: str | None) -> None:
    assert reconsider(ev, effects, SNAP) == reason


def test_observations_about_a_concluded_objective_are_ignored() -> None:
    done = objective(conclusion=Conclusion(kind=ConclusionKind.DELIVERED, at=NOW, note="done"))
    snap = snapshot(objectives=(done,))
    assert reconsider(observation(objective_id=OBJ), Effects(), snap) is None
