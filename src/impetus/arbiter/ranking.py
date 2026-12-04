"""Ranking: which admitted work matters most right now.

Candidates are compared tier by tier, the first difference deciding:

1. the objective's user-assigned priority;
2. time-critical threats to completion (see ``urgency``), and within a threat
   level, less slack first;
3. how many required deliverables the work unlocks;
4. estimated cost, as a share of the objective's budget (cheaper first);
5. a stable order by subject, so ties are deterministic.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import IntEnum
from typing import Protocol, runtime_checkable

from impetus.arbiter.admission import Verdict
from impetus.arbiter.candidates import Candidate
from impetus.arbiter.urgency import Threat, Urgency
from impetus.core.budget import Budget, Usage


class Tier(IntEnum):
    PRIORITY = 1
    THREAT = 2
    UNLOCKS = 3
    COST = 4
    ORDER = 5


@dataclass(frozen=True, slots=True)
class Assessed:
    """A candidate with everything ranking needs to know about it."""

    verdict: Verdict
    urgency: Urgency

    @property
    def candidate(self) -> Candidate:
        return self.verdict.candidate

    @property
    def cost(self) -> Usage:
        return self.verdict.cost


@dataclass(frozen=True, slots=True)
class Rank:
    priority: int
    threat: Threat
    slack_minutes: float
    """+inf without a deadline."""
    unlocks: int
    cost_share: float
    subject: str

    def key(self) -> tuple[object, ...]:
        """Sort key, best first.

        ``sorted`` puts smaller values first, and tuples compare field by field,
        stopping at the first difference, so each field is one tier. Fields where
        higher is better are negated; ``reverse=True`` can't be used instead
        because it would flip every field, including the string tie-break.
        """
        return (
            -self.priority,  # higher priority first
            -self.threat,  # THREATENED (2), then CRITICAL (1), then NONE (0)
            self.slack_minutes,  # less slack first; no deadline is inf, so last
            -self.unlocks,  # more deliverables unlocked first
            self.cost_share,  # cheaper first
            self.subject,  # stable alphabetical tie-break
        )


def rank_of(assessed: Assessed) -> Rank:
    candidate, urgency = assessed.candidate, assessed.urgency
    slack = math.inf if urgency.slack is None else urgency.slack.total_seconds() / 60
    return Rank(
        priority=candidate.objective.priority,
        threat=urgency.threat,
        slack_minutes=slack,
        unlocks=len(candidate.unlocks),
        cost_share=cost_share(assessed.cost, candidate.objective.budget),
        subject=str(candidate.subject),
    )


def cost_share(cost: Usage, budget: Budget) -> float:
    """The largest fraction of any constrained resource's limit that ``cost`` uses."""
    shares = [cost[r] / budget.limit[r] for r in budget.limit.resources if budget.limit[r] > 0]
    return max(shares, default=0.0)


def deciding_tier(better: Rank, worse: Rank) -> Tier:
    """The first tier at which ``better`` beats ``worse``."""
    if better.priority != worse.priority:
        return Tier.PRIORITY
    if (better.threat, -better.slack_minutes) != (worse.threat, -worse.slack_minutes):
        return Tier.THREAT
    if better.unlocks != worse.unlocks:
        return Tier.UNLOCKS
    if better.cost_share != worse.cost_share:
        return Tier.COST
    return Tier.ORDER


def compare(better: Assessed, worse: Assessed) -> str:
    """Why ``worse`` ranks below ``better``, in words."""
    a, b = rank_of(better), rank_of(worse)
    them = better.candidate.outcome
    match deciding_tier(a, b):
        case Tier.PRIORITY:
            return f"objective priority {b.priority} is below {a.priority} for {them!r}"
        case Tier.THREAT:
            if a.threat != b.threat:
                return f"less time-critical than {them!r}, which {better.urgency.consequence}"
            return f"more slack before its deadline than {them!r}"
        case Tier.UNLOCKS:
            return f"unlocks {b.unlocks} deliverable(s) against {a.unlocks} for {them!r}"
        case Tier.COST:
            return f"uses {b.cost_share:.0%} of its budget against {a.cost_share:.0%} for {them!r}"
        case Tier.ORDER:
            return f"tied with {them!r}; ordered by name"


@runtime_checkable
class Ranker(Protocol):
    """Orders admitted work best first, and says why one item ranks below another.

    Swap in an LLM or knowledge-graph scorer by implementing this (or by giving a
    ``Scorer`` to ``ScoreRanker``); the rest of the arbiter is unchanged.
    """

    def rank(self, assessed: Sequence[Assessed]) -> list[Assessed]: ...

    def explain(self, better: Assessed, worse: Assessed) -> str: ...


class RuleRanker:
    """The explicit tiers above."""

    def rank(self, assessed: Sequence[Assessed]) -> list[Assessed]:
        return sorted(assessed, key=lambda a: rank_of(a).key())

    def explain(self, better: Assessed, worse: Assessed) -> str:
        return compare(better, worse)


@dataclass(frozen=True, slots=True)
class Score:
    value: float
    """Higher ranks first."""
    reason: str


@runtime_checkable
class Scorer(Protocol):
    """Judges how valuable work is, e.g. an LLM reading the evidence, or a
    knowledge graph counting the deliverables a goal unblocks."""

    @property
    def name(self) -> str: ...

    def score(self, assessed: Assessed) -> Score: ...


class ScoreRanker:
    """Ranks by an external score, within the user's priorities.

    The objective's priority still comes first, since it is the user's explicit
    instruction and a learned score must not override it. Within a priority,
    higher scores rank first, and the rule tiers break ties.
    """

    def __init__(self, scorer: Scorer) -> None:
        self._scorer = scorer

    def rank(self, assessed: Sequence[Assessed]) -> list[Assessed]:
        scores = {id(a): self._scorer.score(a).value for a in assessed}
        return sorted(
            assessed,
            key=lambda a: (-a.candidate.objective.priority, -scores[id(a)], rank_of(a).key()),
        )

    def explain(self, better: Assessed, worse: Assessed) -> str:
        if better.candidate.objective.priority != worse.candidate.objective.priority:
            return compare(better, worse)
        b, w = self._scorer.score(better), self._scorer.score(worse)
        if b.value == w.value:
            return compare(better, worse)
        return (
            f"{self._scorer.name} scored it {w.value:.2f} against {b.value:.2f}"
            f" for {better.candidate.outcome!r} ({b.reason})"
        )
