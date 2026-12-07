"""Table-driven: each ranking tier, decided in order."""

from dataclasses import dataclass, field
from datetime import timedelta

import pytest

from impetus.arbiter.admission import Verdict
from impetus.arbiter.candidates import Candidate
from impetus.arbiter.ranking import (
    Assessed,
    Ranker,
    RuleRanker,
    Tier,
    compare,
    cost_share,
    deciding_tier,
    rank_of,
)
from impetus.arbiter.urgency import Threat, Urgency
from impetus.core.budget import Budget, Usage
from impetus.core.ids import ObjectiveId
from tests.factories import objective, proposal


@dataclass(frozen=True)
class Option:
    outcome: str
    priority: int = 1
    threat: Threat = Threat.NONE
    slack: float | None = None
    unlocks: int = 0
    cost: float = 1.0
    consequence: str = "no deadline"
    step: float = 0
    """Minutes the work itself takes."""
    budget: Budget = field(default_factory=lambda: Budget(limit=Usage(gpu_hours=10)))

    def assessed(self) -> Assessed:
        obj = objective(
            id=ObjectiveId(f"obj_{self.outcome}"), priority=self.priority, budget=self.budget
        )
        work = proposal(
            self.outcome,
            objective_id=obj.id,
            unlocks=frozenset(f"d{i}" for i in range(self.unlocks)),
            estimated_cost=Usage(gpu_hours=self.cost),
        )
        slack = None if self.slack is None else timedelta(minutes=self.slack)
        return Assessed(
            Verdict(Candidate(obj, proposal=work), work.estimated_cost),
            Urgency(self.threat, slack, self.consequence, timedelta(minutes=self.step)),
        )


CASES = {
    "higher priority wins": (Option("a", priority=2), Option("b", priority=1), Tier.PRIORITY),
    "priority beats time pressure": (
        Option("a", priority=2),
        Option("b", threat=Threat.THREATENED, slack=5),
        Tier.PRIORITY,
    ),
    "threatened beats unthreatened": (
        Option("a", threat=Threat.THREATENED, slack=10),
        Option("b", unlocks=5),
        Tier.THREAT,
    ),
    "threatened beats already late": (
        Option("a", threat=Threat.THREATENED, slack=10),
        Option("b", threat=Threat.CRITICAL, slack=-5),
        Tier.THREAT,
    ),
    "already late beats no threat": (
        Option("a", threat=Threat.CRITICAL, slack=-5),
        Option("b"),
        Tier.THREAT,
    ),
    "less slack wins within a threat level": (
        Option("a", threat=Threat.THREATENED, slack=5),
        Option("b", threat=Threat.THREATENED, slack=25),
        Tier.THREAT,
    ),
    "deadline slack beats none": (Option("a", slack=600), Option("b"), Tier.THREAT),
    "more deliverables unlocked wins": (
        Option("a", unlocks=2),
        Option("b", unlocks=1),
        Tier.UNLOCKS,
    ),
    "unlocks beat cost": (Option("a", unlocks=1, cost=9), Option("b", cost=0.1), Tier.UNLOCKS),
    "cheaper wins the tie": (Option("a", cost=1), Option("b", cost=3), Tier.COST),
    "full tie ordered by name": (Option("a"), Option("b"), Tier.ORDER),
}


@pytest.mark.parametrize(("better", "worse", "tier"), CASES.values(), ids=CASES.keys())
def test_tiers(better: Option, worse: Option, tier: Tier) -> None:
    a, b = better.assessed(), worse.assessed()
    assert RuleRanker().rank([b, a]) == [a, b]
    assert deciding_tier(rank_of(a), rank_of(b)) is tier


def test_explanations_name_the_deciding_tier() -> None:
    def why(better: Option, worse: Option) -> str:
        return compare(better.assessed(), worse.assessed())

    assert why(Option("a", priority=3), Option("b")) == "objective priority 1 is below 3 for 'a'"
    late = Option("a", threat=Threat.THREATENED, slack=15, consequence="takes 45 min and ...")
    assert why(late, Option("b")) == "less time-critical than 'a', which takes 45 min and ..."
    assert why(
        Option("a", threat=Threat.THREATENED, slack=5),
        Option("b", threat=Threat.THREATENED, slack=9),
    ) == ("more slack before its deadline than 'a'")
    assert why(Option("a", unlocks=2), Option("b")) == "unlocks 0 deliverable(s) against 2 for 'a'"
    assert (
        why(Option("a", cost=1), Option("b", cost=5))
        == "uses 50% of its budget against 10% for 'a'"
    )
    assert why(Option("a"), Option("b")) == "tied with 'a'; ordered by name"


def test_cost_share_uses_the_tightest_constrained_resource() -> None:
    budget = Budget(limit=Usage(gpu_hours=10, api_calls=100))
    assert cost_share(Usage(gpu_hours=1, api_calls=50), budget) == 0.5
    assert cost_share(Usage(tokens=1e9), budget) == 0.0
    assert cost_share(Usage(gpu_hours=1), Budget(limit=Usage())) == 0.0


def test_rule_ranker_is_a_ranker() -> None:
    assert isinstance(RuleRanker(), Ranker)
