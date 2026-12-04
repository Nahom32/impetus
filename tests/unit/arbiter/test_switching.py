"""Table-driven: when a better-ranked challenger may interrupt the active goal."""

from dataclasses import replace

import pytest

from impetus.arbiter.admission import Verdict
from impetus.arbiter.candidates import Candidate
from impetus.arbiter.ranking import Assessed, Tier
from impetus.arbiter.switching import SwitchingPolicy
from impetus.arbiter.urgency import Threat
from impetus.core.ids import JobId
from impetus.core.lifecycle import GoalState
from tests.factories import goal
from tests.unit.arbiter.test_ranking import Option


def active(option: Option, *, jobs: bool = False) -> Assessed:
    """``option`` as the active goal, optionally with a job running."""
    base = option.assessed()
    running = goal(
        "active",
        GoalState.ACTIVE,
        objective_id=base.candidate.objective.id,
        target_outcome=option.outcome,
        unlocks=base.candidate.unlocks,
        outstanding_jobs=frozenset({JobId("job_1")}) if jobs else frozenset(),
    )
    candidate = Candidate(base.candidate.objective, running)
    return replace(base, verdict=Verdict(candidate, base.cost))


POLICY = SwitchingPolicy()

CASES = {
    "higher priority interrupts": (Option("cur"), Option("new", priority=2), False, True),
    "deadline threat interrupts": (
        Option("cur"),
        Option("new", threat=Threat.THREATENED, slack=5),
        False,
        True,
    ),
    "two more deliverables interrupt": (Option("cur"), Option("new", unlocks=2), False, True),
    "one more deliverable does not": (Option("cur"), Option("new", unlocks=1), False, False),
    "cheaper never interrupts": (Option("cur", cost=9), Option("new", cost=0.1), False, False),
    "a tie never interrupts": (Option("cur"), Option("new"), False, False),
    "running jobs: priority still interrupts": (
        Option("cur"),
        Option("new", priority=2),
        True,
        True,
    ),
    "running jobs: threat still interrupts": (
        Option("cur"),
        Option("new", threat=Threat.THREATENED, slack=5),
        True,
        True,
    ),
    "running jobs: unlocks no longer interrupt": (
        Option("cur"),
        Option("new", unlocks=5),
        True,
        False,
    ),
}


@pytest.mark.parametrize(
    ("current", "challenger", "jobs", "switch"), CASES.values(), ids=CASES.keys()
)
def test_hysteresis(current: Option, challenger: Option, jobs: bool, switch: bool) -> None:
    decision = POLICY.decide(active(current, jobs=jobs), challenger.assessed())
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

    busy = POLICY.decide(active(Option("cur"), jobs=True), Option("new", unlocks=3).assessed())
    assert busy.reason.endswith("not enough to interrupt it while its jobs are running")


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
