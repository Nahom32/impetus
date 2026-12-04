from typing import Any

from impetus.core.budget import Usage
from impetus.core.ids import AttemptId, EventId, GoalId, ObjectiveId
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.protocols import Motive
from impetus.core.records import (
    Event,
    EventKind,
    Evidence,
    Goal,
    Outcome,
    OutcomeStatus,
    Provenance,
)
from impetus.motives.builtin.evidence_check import EvidenceCheck
from tests.factories import NOW, OBJ, evidence, goal, objective, snapshot

MOTIVE = EvidenceCheck(attributes=frozenset({"eval_split"}), estimated_cost=Usage(gpu_hours=1))


def split(run: str, value: str, **data: Any) -> Evidence:
    return evidence(f"run {run} finished", refs=(run,), data={"eval_split": value, **data})


RUN_A = goal(
    "run_a",
    GoalState.SATISFIED,
    target_outcome="run explainer A",
    evidence=(split("A", "split-1"),),
    unlocks=frozenset({"comparison table"}),
)


def outcome(*found: Evidence, goal_id: str = "run_b") -> Event:
    return Event(
        id=EventId("evt_1"),
        kind=EventKind.OUTCOME,
        occurred_at=NOW,
        provenance=Provenance(source="executor", received_at=NOW),
        outcome=Outcome(
            goal_id=GoalId(goal_id),
            attempt_id=AttemptId(f"{goal_id}/attempt-1"),
            status=OutcomeStatus.SUCCEEDED,
            evidence=found,
        ),
    )


def observation(found: Evidence, objective_id: ObjectiveId | None = OBJ) -> Event:
    return Event(
        id=EventId("evt_2"),
        kind=EventKind.OBSERVATION,
        occurred_at=NOW,
        provenance=Provenance(source=found.source, received_at=NOW),
        objective_id=objective_id,
        payload={"claim": found.claim, "refs": list(found.refs), "data": dict(found.data)},
    )


def run_b(*found: Evidence) -> Goal:
    return goal("run_b", GoalState.BLOCKED, target_outcome="run explainer B", evidence=found)


def test_is_a_motive() -> None:
    assert isinstance(MOTIVE, Motive)


def test_conflicting_splits_propose_a_correction() -> None:
    new = split("B", "split-2")
    [p] = MOTIVE.propose(outcome(new), snapshot(RUN_A, run_b(new)))
    assert p.objective_id == OBJ
    assert p.target_outcome == "reconcile eval_split across results"
    assert p.required_capability == "validate"
    assert p.estimated_cost == Usage(gpu_hours=1)
    summary, *cited = p.evidence
    assert summary.claim == "results disagree on eval_split: split-1, split-2"
    assert summary.refs == ("split-1", "split-2")
    assert cited == [split("A", "split-1"), new]
    assert p.unlocks == {"comparison table"}


def test_agreeing_splits_propose_nothing() -> None:
    new = split("B", "split-1")
    assert MOTIVE.propose(outcome(new), snapshot(RUN_A, run_b(new))) == []


def test_evidence_not_yet_attached_is_still_compared() -> None:
    assert len(MOTIVE.propose(outcome(split("B", "split-2")), snapshot(RUN_A, run_b()))) == 1


def test_observation_under_the_objective() -> None:
    found = evidence("benchmark config read", source="config", data={"eval_split": "split-9"})
    [p] = MOTIVE.propose(observation(found), snapshot(RUN_A))
    assert p.evidence[0].refs == ("split-1", "split-9")


def test_unwatched_attributes_are_ignored() -> None:
    new = evidence("run B finished", data={"seed": 2})
    other = goal("run_a", GoalState.SATISFIED, evidence=(evidence("x", data={"seed": 1}),))
    assert MOTIVE.propose(outcome(new), snapshot(other, run_b(new))) == []


def test_event_without_watched_evidence_does_not_recheck() -> None:
    conflicting = goal("run_c", GoalState.SATISFIED, evidence=(split("C", "split-3"),))
    unrelated = outcome(evidence("progress"))
    assert MOTIVE.propose(unrelated, snapshot(RUN_A, conflicting, run_b())) == []


def test_closed_goals_are_not_compared() -> None:
    dropped = goal(
        "run_a",
        GoalState.CLOSED,
        evidence=(split("A", "split-1"),),
        closure_reason=ClosureReason.CANCELLED,
    )
    new = split("B", "split-2")
    assert MOTIVE.propose(outcome(new), snapshot(dropped, run_b(new))) == []


def test_other_objectives_are_not_compared() -> None:
    other_obj = objective(id=ObjectiveId("obj_other"))
    elsewhere = goal(
        "run_x", GoalState.SATISFIED, objective_id=other_obj.id, evidence=(split("X", "split-1"),)
    )
    new = split("B", "split-2")
    snap = snapshot(elsewhere, run_b(new), objectives=(objective(), other_obj))
    assert MOTIVE.propose(outcome(new), snap) == []


def test_event_without_objective_or_known_goal() -> None:
    assert MOTIVE.propose(outcome(split("B", "split-2"), goal_id="gone"), snapshot(RUN_A)) == []
    found = split("B", "split-2")
    assert MOTIVE.propose(observation(found, objective_id=None), snapshot(RUN_A)) == []


def test_several_attributes_each_checked() -> None:
    motive = EvidenceCheck(attributes=frozenset({"eval_split", "metric"}))
    first = goal(
        "run_a",
        GoalState.SATISFIED,
        evidence=(split("A", "split-1", metric="fidelity"),),
    )
    new = split("B", "split-2", metric="sparsity")
    outcomes = [p.target_outcome for p in motive.propose(outcome(new), snapshot(first, run_b(new)))]
    assert outcomes == ["reconcile eval_split across results", "reconcile metric across results"]


def reconciled(*values: str) -> Goal:
    """A finished reconciliation of ``values``, as the motive proposed it."""
    summary = Evidence(
        source=MOTIVE.name,
        claim="results disagree on eval_split",
        observed_at=NOW,
        refs=values,
        data={"attribute": "eval_split", "values": list(values)},
    )
    return goal(
        "reconcile",
        GoalState.SATISFIED,
        target_outcome="reconcile eval_split across results",
        evidence=(summary,),
    )


def test_a_disagreement_already_reconciled_is_not_proposed_again() -> None:
    snap = snapshot(
        goal("run_a", evidence=(split("A", "split-1"),)),
        run_b(split("B", "split-2")),
        goal("run_c", GoalState.BLOCKED, target_outcome="run explainer C"),
        reconciled("split-1", "split-2"),
    )
    assert MOTIVE.propose(outcome(split("C", "split-1"), goal_id="run_c"), snap) == []


def test_a_new_value_reopens_the_question() -> None:
    snap = snapshot(
        goal("run_a", evidence=(split("A", "split-1"),)),
        run_b(split("B", "split-2")),
        goal("run_c", GoalState.BLOCKED, target_outcome="run explainer C"),
        reconciled("split-1", "split-2"),
    )
    [proposal] = MOTIVE.propose(outcome(split("C", "split-3"), goal_id="run_c"), snap)
    assert proposal.evidence[0].data["values"] == ("split-1", "split-2", "split-3")


def test_splits_read_from_free_text_are_compared_too() -> None:
    read = observation(
        Evidence(
            source="interpreter:model",
            claim="read a colleague's note",
            observed_at=NOW,
            data={
                "findings": [
                    {
                        "claim": "run B used split-2",
                        "refs": ["B"],
                        "data": {"eval_split": "split-2"},
                        "confidence": 0.9,
                    }
                ]
            },
        )
    )
    [p] = MOTIVE.propose(read, snapshot(RUN_A))
    assert p.evidence[0].claim == "results disagree on eval_split: split-1, split-2"
