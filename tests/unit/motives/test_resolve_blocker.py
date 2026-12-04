from typing import Any

import pytest

from impetus.core.budget import Usage
from impetus.core.ids import AttemptId, EventId, GoalId
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import Motive
from impetus.core.records import Event, EventKind, Outcome, OutcomeStatus, Provenance
from impetus.motives.builtin.resolve_blocker import ResolveBlocker
from tests.factories import NOW, OBJ, evidence, goal, snapshot

RUN = goal(
    "run_c",
    GoalState.BLOCKED,
    target_outcome="run explainer C",
    unlocks=frozenset({"comparison table"}),
)
MOTIVE = ResolveBlocker(capability="diagnose", estimated_cost=Usage(gpu_hours=0.5))


def outcome_event(status: OutcomeStatus, goal_id: str = "run_c") -> Event:
    return Event(
        id=EventId("evt_1"),
        kind=EventKind.OUTCOME,
        occurred_at=NOW,
        provenance=Provenance(source="executor", received_at=NOW),
        outcome=Outcome(
            goal_id=GoalId(goal_id),
            attempt_id=AttemptId(f"{goal_id}/attempt-1"),
            status=status,
            evidence=(evidence("CUDA out of memory"),),
            artifacts=("log.txt",),
        ),
    )


def observation(**data: Any) -> Event:
    return Event(
        id=EventId("evt_2"),
        kind=EventKind.OBSERVATION,
        occurred_at=NOW,
        provenance=Provenance(source="monitor", received_at=NOW),
        objective_id=OBJ,
        payload={"claim": "dataset mirror is down", "refs": ["mirror-1"], "data": data},
    )


def test_is_a_motive() -> None:
    assert isinstance(MOTIVE, Motive)
    assert MOTIVE.subscriptions == {EventKind.OUTCOME, EventKind.OBSERVATION}


def test_failed_attempt_proposes_unblocking() -> None:
    [p] = MOTIVE.propose(outcome_event(OutcomeStatus.FAILED), snapshot(RUN))
    assert p.objective_id == OBJ
    assert p.target_outcome == "unblock run explainer C"
    assert p.proposed_by == "resolve_blocker"
    assert p.required_capability == "diagnose"
    assert p.estimated_cost == Usage(gpu_hours=0.5)
    assert p.unlocks == {"comparison table"}
    assert p.evidence[0] == evidence("CUDA out of memory")
    assert p.evidence[1].claim == "attempt run_c/attempt-1 at run explainer C failed"
    assert p.evidence[1].refs == ("run_c/attempt-1", "log.txt")


@pytest.mark.parametrize(
    "status", [OutcomeStatus.SUCCEEDED, OutcomeStatus.PROGRESS, OutcomeStatus.CANCELLED]
)
def test_other_outcomes_propose_nothing(status: OutcomeStatus) -> None:
    assert MOTIVE.propose(outcome_event(status), snapshot(RUN)) == []


def test_observation_naming_a_blocked_goal() -> None:
    [p] = MOTIVE.propose(observation(blocks="run_c"), snapshot(RUN))
    assert p.target_outcome == "unblock run explainer C"
    assert p.evidence[0].claim == "dataset mirror is down"
    assert p.evidence[0].refs == ("mirror-1",)


def test_failure_and_observation_propose_the_same_outcome() -> None:
    [a] = MOTIVE.propose(outcome_event(OutcomeStatus.FAILED), snapshot(RUN))
    [b] = MOTIVE.propose(observation(blocks="run_c"), snapshot(RUN))
    assert a.dedup_key == b.dedup_key


@pytest.mark.parametrize("data", [{}, {"blocks": "unknown"}, {"blocks": 3}])
def test_observation_without_a_known_blocked_goal(data: dict[str, Any]) -> None:
    assert MOTIVE.propose(observation(**data), snapshot(RUN)) == []


def test_unknown_goal() -> None:
    assert MOTIVE.propose(outcome_event(OutcomeStatus.FAILED, "gone"), snapshot(RUN)) == []


@pytest.mark.parametrize("state", [GoalState.SATISFIED, GoalState.CLOSED])
def test_finished_goals_are_not_unblocked(state: GoalState) -> None:
    done = goal("run_c", state, target_outcome="run explainer C")
    assert MOTIVE.propose(outcome_event(OutcomeStatus.FAILED), snapshot(done)) == []


def test_unblocking_work_is_not_unblocked_again() -> None:
    fix = goal("run_c", GoalState.ACTIVE, target_outcome="unblock run explainer C")
    assert MOTIVE.propose(outcome_event(OutcomeStatus.FAILED), snapshot(fix)) == []


def test_other_event_kinds() -> None:
    timer = Event(
        id=EventId("evt_3"),
        kind=EventKind.TIMER,
        occurred_at=NOW,
        provenance=Provenance(source="timer", received_at=NOW),
    )
    assert MOTIVE.propose(timer, snapshot(RUN)) == []
