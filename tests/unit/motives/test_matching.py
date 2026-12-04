from collections.abc import Sequence

import pytest

from impetus.core.ids import EventId, ObjectiveId
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.records import Event, EventKind, Proposal, Provenance
from impetus.core.snapshot import Snapshot
from impetus.motives.matching import OutcomeMatcher
from impetus.motives.registry import MotiveRegistry
from tests.factories import NOW, goal, objective, proposal, snapshot
from tests.fakes import FakeEmbedder

VALIDATE = "validate finished runs"
PARAPHRASE = "check the completed runs"
SEARCH = "search for more explainers"
EMBEDDER = FakeEmbedder(
    {
        VALIDATE: [1.0, 0.0, 0.0],
        PARAPHRASE: [0.95, 0.05, 0.0],
        "double-check results of runs": [0.9, 0.1, 0.0],
        SEARCH: [0.0, 0.0, 1.0],
    }
)
MATCHER = OutcomeMatcher(EMBEDDER, threshold=0.9)
OTHER = objective(id=ObjectiveId("obj_other"))


def test_paraphrase_takes_the_open_goals_wording() -> None:
    open_goal = goal("v", GoalState.READY, target_outcome=VALIDATE)
    [aligned] = MATCHER.align([proposal(PARAPHRASE)], snapshot(open_goal))
    assert aligned.target_outcome == VALIDATE
    assert aligned.dedup_key == open_goal.dedup_key
    note = aligned.evidence[-1]
    assert note.source == "outcome_matcher"
    assert note.claim == f"'{PARAPHRASE}' matches open goal v: '{VALIDATE}'"
    assert note.data["proposed"] == PARAPHRASE


def test_unrelated_outcomes_are_left_alone() -> None:
    open_goal = goal("v", GoalState.READY, target_outcome=VALIDATE)
    original = proposal(SEARCH)
    assert MATCHER.align([original], snapshot(open_goal)) == [original]


def test_exact_matches_are_left_alone() -> None:
    original = proposal("Validate finished  runs")
    open_goal = goal("v", GoalState.READY, target_outcome=VALIDATE)
    assert MATCHER.align([original], snapshot(open_goal)) == [original]


def test_paraphrases_within_a_round_merge_into_the_first() -> None:
    first, second = MATCHER.align(
        [proposal(PARAPHRASE), proposal("double-check results of runs")], snapshot()
    )
    assert first.target_outcome == PARAPHRASE
    assert second.target_outcome == PARAPHRASE
    assert first.dedup_key == second.dedup_key


def test_finished_goals_are_not_matched() -> None:
    done = goal("v", GoalState.SATISFIED, target_outcome=VALIDATE)
    closed = goal(
        "w",
        GoalState.CLOSED,
        target_outcome=VALIDATE + " again",
        closure_reason=ClosureReason.CANCELLED,
    )
    original = proposal(PARAPHRASE)
    assert MATCHER.align([original], snapshot(done, closed)) == [original]


def test_other_objectives_are_not_matched() -> None:
    elsewhere = goal("v", GoalState.READY, target_outcome=VALIDATE, objective_id=OTHER.id)
    original = proposal(PARAPHRASE)
    snap = snapshot(elsewhere, objectives=(objective(), OTHER))
    assert MATCHER.align([original], snap) == [original]


def test_threshold_is_validated() -> None:
    with pytest.raises(ValueError, match="threshold"):
        OutcomeMatcher(EMBEDDER, threshold=0)


def test_embeds_each_text_once_per_round() -> None:
    embedder = FakeEmbedder(dict(EMBEDDER.vectors))
    OutcomeMatcher(embedder).align(
        [proposal(PARAPHRASE), proposal(PARAPHRASE, proposed_by="other")],
        snapshot(goal("v", GoalState.READY, target_outcome=VALIDATE)),
    )
    assert sorted(embedder.calls) == sorted([VALIDATE, PARAPHRASE])


# ------------------------------------------------------------ in the registry

EVENT = Event(
    id=EventId("evt_1"),
    kind=EventKind.OBSERVATION,
    occurred_at=NOW,
    provenance=Provenance(source="test", received_at=NOW),
    payload={"claim": "x"},
)


class Fixed:
    subscriptions = frozenset({EventKind.OBSERVATION})

    def __init__(self, name: str, outcome: str) -> None:
        self.name = name
        self._outcome = outcome

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        return [proposal(self._outcome, proposed_by=self.name)]


def test_registry_merges_paraphrases_with_a_matcher() -> None:
    motives = [Fixed("a", VALIDATE), Fixed("b", PARAPHRASE), Fixed("c", SEARCH)]
    with_matcher = MotiveRegistry(motives, matcher=MATCHER).propose(EVENT, snapshot())
    assert [p.target_outcome for p in with_matcher.proposals] == [VALIDATE, SEARCH]
    assert with_matcher.proposals[0].proposed_by == "a, b"
    without = MotiveRegistry(motives).propose(EVENT, snapshot())
    assert len(without.proposals) == 3


def test_registry_falls_back_to_exact_merging_if_embedding_fails() -> None:
    class Broken:
        model = "broken"

        def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
            raise ConnectionError("embedding service down")

    registry = MotiveRegistry(
        [Fixed("a", VALIDATE), Fixed("b", PARAPHRASE)], matcher=OutcomeMatcher(Broken())
    )
    result = registry.propose(EVENT, snapshot())
    assert len(result.proposals) == 2
    [failure] = result.failures
    assert failure.motive == "outcome_matcher"
    assert "embedding service down" in failure.reason
