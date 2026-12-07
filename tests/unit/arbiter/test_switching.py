"""Table-driven: when a better-ranked challenger may interrupt the active goal."""

from dataclasses import replace
from datetime import timedelta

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


def test_by_default_less_slack_alone_interrupts() -> None:
    challenger = Option("new", slack=120).assessed()
    assert POLICY.decide(active(Option("cur", slack=300)), challenger).switch
    assert not STRICT.decide(active(Option("cur", slack=300)), challenger).switch


def test_strict_switching_says_why_it_keeps_the_active_goal() -> None:
    keep = STRICT.decide(active(Option("cur", slack=300)), Option("new", slack=120).assessed())
    assert keep.reason == (
        "keeping 'cur': 'new' has less slack (more slack before its deadline than 'new'),"
        " but its deadline is not threatened"
    )


# ------------------------------------------------------------ wait margin
# Slack and steps in minutes, from R4 (validation 6 h 45 min of slack, the
# recheck 2 h 45 min, both 90 min) and S4 (T-1's diagnosis 3 h 30 min, T-2's
# 2 h 30 min, both 2 h) in docs/milestone1-domains.md.

R4_ACTIVE, R4_CHALLENGER = Option("validate", slack=405, step=90), Option("recheck", slack=165)
S4_ACTIVE, S4_CHALLENGER = (
    Option("diagnose T-1", slack=210, step=120),
    Option("diagnose T-2", slack=150),
)


def margin(minutes: float) -> SwitchingPolicy:
    return SwitchingPolicy(wait_margin=timedelta(minutes=minutes))


MARGIN_CASES = {
    "R4, margin 30: waiting leaves 75 min, keep": (30, R4_ACTIVE, R4_CHALLENGER, False),
    "R4, margin 75: waiting leaves exactly the margin, switch": (
        75,
        R4_ACTIVE,
        R4_CHALLENGER,
        True,
    ),
    "S4, margin 0: waiting leaves 30 min, keep": (0, S4_ACTIVE, S4_CHALLENGER, False),
    "S4, margin 30: waiting leaves exactly the margin, switch": (
        30,
        S4_ACTIVE,
        S4_CHALLENGER,
        True,
    ),
    "margin 0: waiting would miss the deadline, switch": (
        0,
        Option("cur", slack=300, step=120),
        Option("new", slack=100),
        True,
    ),
    "a threatened deadline still interrupts": (
        30,
        Option("cur", slack=300, step=120),
        Option("new", threat=Threat.THREATENED, slack=20),
        True,
    ),
    "higher priority still interrupts": (
        30,
        Option("cur", step=600),
        Option("new", priority=2),
        True,
    ),
}


@pytest.mark.parametrize(
    ("minutes", "current", "challenger", "switch"),
    MARGIN_CASES.values(),
    ids=MARGIN_CASES.keys(),
)
def test_the_wait_margin_interrupts_only_if_waiting_leaves_too_little_slack(
    minutes: float, current: Option, challenger: Option, switch: bool
) -> None:
    decision = margin(minutes).decide(active(current), challenger.assessed())
    assert decision.switch is switch


def test_the_wait_margin_says_why_it_keeps_the_active_goal() -> None:
    keep = margin(30).decide(active(R4_ACTIVE), R4_CHALLENGER.assessed())
    assert keep.reason == (
        "keeping 'validate': 'recheck' has less slack (more slack before its deadline"
        " than 'recheck'), but waiting 1 h 30 min for 'validate' still leaves it 1 h 15 min"
    )


def test_without_a_wait_margin_less_slack_alone_interrupts_as_before() -> None:
    assert POLICY.wait_margin is None
    assert POLICY.decide(active(R4_ACTIVE), R4_CHALLENGER.assessed()).switch
    assert POLICY.decide(active(S4_ACTIVE), S4_CHALLENGER.assessed()).switch


def test_the_wait_margin_must_not_be_negative() -> None:
    with pytest.raises(ValueError, match="wait_margin"):
        margin(-1)
