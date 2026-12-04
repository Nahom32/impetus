"""Scorers (LLM, knowledge graph) plug into the same arbiter through ``Ranker``."""

from dataclasses import dataclass

from impetus.arbiter.policy import RuleArbiter
from impetus.arbiter.ranking import Assessed, Ranker, Score, Scorer, ScoreRanker
from impetus.core.budget import Budget, Usage
from impetus.core.ids import DecisionId, EventId, GoalId, ObjectiveId
from impetus.core.records import DecisionAction, Event, EventKind, Provenance
from tests.factories import NOW, OBJ, objective, proposal, snapshot
from tests.unit.arbiter.helpers import registry, skill
from tests.unit.arbiter.test_ranking import Option

TRIGGER = Event(
    id=EventId("evt_1"),
    kind=EventKind.OBSERVATION,
    occurred_at=NOW,
    provenance=Provenance(source="test", received_at=NOW),
    objective_id=OBJ,
    payload={"claim": "x"},
)


@dataclass
class GraphScorer:
    """Stands in for a knowledge graph: how many deliverables each outcome unblocks
    downstream, which the motives' own ``unlocks`` may not know about."""

    downstream: dict[str, int]
    name: str = "knowledge graph"

    def score(self, assessed: Assessed) -> Score:
        count = self.downstream.get(assessed.candidate.outcome, 0)
        return Score(float(count), f"unblocks {count} deliverables downstream")


def test_scorers_and_rankers_satisfy_their_protocols() -> None:
    assert isinstance(GraphScorer({}), Scorer)
    assert isinstance(ScoreRanker(GraphScorer({})), Ranker)


def test_score_reorders_within_a_priority() -> None:
    a, b = Option("a", unlocks=3).assessed(), Option("b").assessed()
    ranker = ScoreRanker(GraphScorer({"b": 5, "a": 1}))
    assert ranker.rank([a, b]) == [b, a]
    assert ranker.explain(b, a) == (
        "knowledge graph scored it 1.00 against 5.00 for 'b' (unblocks 5 deliverables downstream)"
    )


def test_score_never_overrides_user_priority() -> None:
    important, valuable = Option("a", priority=2).assessed(), Option("b").assessed()
    ranker = ScoreRanker(GraphScorer({"b": 100}))
    assert ranker.rank([valuable, important]) == [important, valuable]
    assert ranker.explain(important, valuable) == "objective priority 1 is below 2 for 'a'"


def test_equal_scores_fall_back_to_the_rules() -> None:
    cheap, dear = Option("a", cost=1).assessed(), Option("b", cost=5).assessed()
    ranker = ScoreRanker(GraphScorer({}))
    assert ranker.rank([dear, cheap]) == [cheap, dear]
    assert ranker.explain(cheap, dear).startswith("uses 50% of its budget")


def test_arbiter_uses_the_plugged_in_ranker() -> None:
    obj = objective(budget=Budget(limit=Usage(gpu_hours=10)))
    search = proposal("search papers", required_capability="search", unlocks=frozenset({"x"}))
    validate = proposal("validate runs")
    arbiter = RuleArbiter(
        ranker=ScoreRanker(GraphScorer({"validate runs": 4})),
        new_decision_id=lambda: DecisionId("dec_1"),
        new_goal_id=lambda: GoalId("goal_new"),
    )
    decision = arbiter.decide(
        TRIGGER,
        snapshot(objectives=(obj,)),
        [search, validate],
        registry(skill("validate"), skill("search")),
    )
    assert decision.action is DecisionAction.DISPATCH
    [chosen] = [a for a in decision.alternatives if a.selected]
    assert chosen.subject == validate.dedup_key
    [other] = [a for a in decision.alternatives if not a.selected]
    assert other.reason.startswith("ranked lower: knowledge graph scored it 0.00 against 4.00")
    assert ObjectiveId("obj_compare") == decision.objective_id
