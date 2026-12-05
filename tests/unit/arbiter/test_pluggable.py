"""Scorers (LLM, knowledge graph) plug into the same arbiter through ``Ranker``, and
other goal-selection policies through ``Selection``."""

from collections.abc import Sequence
from dataclasses import dataclass

from impetus.arbiter.candidates import Waiting
from impetus.arbiter.policy import RuleArbiter
from impetus.arbiter.ranking import Assessed, Ranker, RuleRanker, Score, Scorer, ScoreRanker
from impetus.arbiter.selection import RuleStopping, Selection, Stop, Stopping, Switching
from impetus.arbiter.switching import Switch, SwitchingPolicy
from impetus.core.budget import Budget, Usage
from impetus.core.ids import DecisionId, EventId, GoalId, ObjectiveId
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import DeliveryCheck
from impetus.core.records import DecisionAction, Event, EventKind, Provenance
from impetus.core.snapshot import Snapshot
from tests.factories import NOW, OBJ, goal, objective, proposal, snapshot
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


# ------------------------------------------------------------ goal selection


@dataclass
class NeverSwitch:
    def decide(self, active: Assessed, challenger: Assessed) -> Switch:
        return Switch(False, "never interrupts")


@dataclass
class DeliverWhenIdle:
    """Ignores the delivery check, and delivers whenever nothing can run."""

    def ready(
        self,
        trigger: Event,
        snapshot: Snapshot,
        delivery: DeliveryCheck | None,
        assessed: Sequence[Assessed],
        waiting: Sequence[Waiting],
    ) -> Stop | None:
        return None

    def idle(
        self,
        trigger: Event,
        snapshot: Snapshot,
        assessed: Sequence[Assessed],
        waiting: Sequence[Waiting],
    ) -> Stop:
        return Stop(DecisionAction.DELIVER, "the queue is drained", OBJ)


def test_the_default_selection_is_impetus_rules() -> None:
    selection = Selection()
    assert isinstance(selection.ranker, RuleRanker)
    assert isinstance(selection.switching, SwitchingPolicy)
    assert isinstance(selection.stopping, RuleStopping)
    assert isinstance(NeverSwitch(), Switching)
    assert isinstance(DeliverWhenIdle(), Stopping)


def test_arbiter_uses_the_plugged_in_switching_and_stopping() -> None:
    obj = objective(budget=Budget(limit=Usage(gpu_hours=10)))
    validate = proposal("validate runs", unlocks=frozenset({"a", "b", "c", "d"}))
    selection = Selection(switching=NeverSwitch(), stopping=DeliverWhenIdle())
    arbiter = RuleArbiter(
        ranker=selection.ranker,
        switching=selection.switching,
        stopping=selection.stopping,
        new_decision_id=lambda: DecisionId("dec_1"),
        new_goal_id=lambda: GoalId("goal_new"),
    )
    busy = goal("cur", GoalState.ACTIVE, target_outcome="work on cur")
    decision = arbiter.decide(
        TRIGGER, snapshot(busy, objectives=(obj,)), [validate], registry(skill("validate"))
    )
    assert decision.action is DecisionAction.CONTINUE
    assert decision.rationale == "never interrupts"

    idle = arbiter.decide(TRIGGER, snapshot(objectives=(obj,)), [], registry())
    assert (idle.action, idle.rationale) == (DecisionAction.DELIVER, "the queue is drained")
