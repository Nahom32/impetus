"""Table-driven: when a better-ranked challenger may interrupt the active goal."""

from dataclasses import replace

import pytest

from impetus.arbiter.admission import Verdict
from impetus.arbiter.candidates import Candidate
from impetus.arbiter.ranking import Assessed, Tier
from impetus.arbiter.switching import SwitchingPolicy
from impetus.arbiter.urgency import Threat
from impetus.core.lifecycle import GoalState
from tests.factories import goal
from tests.unit.arbiter.test_ranking import Option


def active(option: Option) -> Assessed:
    """``option`` as the active goal."""
    base = option.assessed()
    running = goal(
        "active",
        GoalState.ACTIVE,
        objective_id=base.candidate.objective.id,
        target_outcome=option.outcome,
        unlocks=base.candidate.unlocks,
    )
    candidate = Candidate(base.candidate.objective, running)
    return replace(base, verdict=Verdict(candidate, base.cost))


POLICY = SwitchingPolicy()

CASES = {
    "higher priority interrupts": (Option("cur"), Option("new", priority=2), True),
    "deadline threat interrupts": (
        Option("cur"),
        Option("new", threat=Threat.THREATENED, slack=5),
        True,
    ),
    "two more deliverables interrupt": (Option("cur"), Option("new", unlocks=2), True),
    "one more deliverable does not": (Option("cur"), Option("new", unlocks=1), False),
    "cheaper never interrupts": (Option("cur", cost=9), Option("new", cost=0.1), False),
    "a tie never interrupts": (Option("cur"), Option("new"), False),
}


@pytest.mark.parametrize(("current", "challenger", "switch"), CASES.values(), ids=CASES.keys())
def test_hysteresis(current: Option, challenger: Option, switch: bool) -> None:
    decision = POLICY.decide(active(current), challenger.assessed())
    assert decision.switch is switch


def test_reasons() -> None:
    switch = POLICY.decide(active(Option("cur")), Option("new", priority=2).assessed())
    assert switch.reason == (
        "switching from 'cur' to 'new' (objective priority 1 is below 2 for 'new')"
    )

    small = POLICY.decide(active(Option("cur")), Option("new", unlocks=1).assessed())
    assert small.reason == (
        "keeping 'cur': 'new' unlocks 1 more deliverable(s), below the interruption cost of 2"
    )

    cheap = POLICY.decide(active(Option("cur", cost=5)), Option("new", cost=1).assessed())
    assert cheap.reason.startswith("keeping 'cur': 'new' leads only on cost (")


def test_policy_is_configurable() -> None:
    eager = SwitchingPolicy(interruptible_by=Tier.COST, unlock_margin=1)
    assert eager.decide(active(Option("cur", cost=5)), Option("new", cost=1).assessed()).switch
    assert eager.decide(active(Option("cur")), Option("new", unlocks=1).assessed()).switch
    stubborn = SwitchingPolicy(interruptible_by=Tier.PRIORITY)
    assert not stubborn.decide(
        active(Option("cur")), Option("new", threat=Threat.THREATENED, slack=5).assessed()
    ).switch


def test_unlock_margin_must_be_positive() -> None:
    with pytest.raises(ValueError, match="unlock_margin"):
        SwitchingPolicy(unlock_margin=0)


STRICT = SwitchingPolicy(slack_alone_interrupts=False)

STRICT_CASES = {
    "less slack alone does not": (Option("cur", slack=300), Option("new", slack=120), False),
    "a threatened deadline does": (
        Option("cur", slack=300),
        Option("new", threat=Threat.THREATENED, slack=5),
        True,
    ),
    "a deadline that cannot be met does": (
        Option("cur"),
        Option("new", threat=Threat.CRITICAL, slack=-10),
        True,
    ),
    "higher priority still does": (Option("cur"), Option("new", priority=2), True),
}


@pytest.mark.parametrize(
    ("current", "challenger", "switch"), STRICT_CASES.values(), ids=STRICT_CASES.keys()
)
def test_strict_switching_needs_a_threatened_deadline(
    current: Option, challenger: Option, switch: bool
) -> None:
    decision = STRICT.decide(active(current), challenger.assessed())
    assert decision.switch is switch


def test_by_default_less_slack_alone_does_not_interrupt() -> None:
    assert POLICY == STRICT
    earlier = SwitchingPolicy(slack_alone_interrupts=True)
    challenger = Option("new", slack=120).assessed()
    assert not POLICY.decide(active(Option("cur", slack=300)), challenger).switch
    assert earlier.decide(active(Option("cur", slack=300)), challenger).switch


def test_strict_switching_says_why_it_keeps_the_active_goal() -> None:
    keep = STRICT.decide(active(Option("cur", slack=300)), Option("new", slack=120).assessed())
    assert keep.reason == (
        "keeping 'cur': 'new' has less slack (more slack before its deadline than 'new'),"
        " but its deadline is not threatened"
    )
