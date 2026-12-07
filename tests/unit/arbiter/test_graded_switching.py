"""The switching rules of the graded-selection comparison: the deadline guard,
``Guarded``, ``DiscreteInformed``, and ``GradedSwitching``."""

from dataclasses import dataclass, field

import pytest

from impetus.arbiter.admission import Verdict
from impetus.arbiter.candidates import Candidate
from impetus.arbiter.graded import (
    DiscreteInformed,
    GradedParams,
    GradedSwitching,
    Guarded,
    guard,
    value,
)
from impetus.arbiter.ranking import Assessed
from impetus.arbiter.selection import ContextualSwitching, SwitchContext
from impetus.arbiter.switching import Switch
from tests.factories import NOW, proposal
from tests.unit.arbiter.test_graded import option

# The active goal's step takes 15 minutes, so the guard fires only for a
# challenger with under 15 minutes of slack.
ACTIVE = option("active", work=15)


def ctx(*others: Assessed, progress: float | None = None) -> SwitchContext:
    return SwitchContext(NOW, (ACTIVE, *others), progress)


# ------------------------------------------------------------------------ guard


def test_the_guard_fires_when_waiting_would_leave_no_slack() -> None:
    tight = option("tight", work=60, due=70)  # 10 minutes of slack, less than 15
    why = guard(ACTIVE, tight)
    assert why is not None
    assert "waiting 15 min" in why


@pytest.mark.parametrize("due", [None, 75, 200])
def test_the_guard_is_quiet_with_slack_to_wait(due: float | None) -> None:
    assert guard(ACTIVE, option("fine", work=60, due=due)) is None


# ---------------------------------------------------------------------- Guarded


@dataclass
class Never:
    seen: list[SwitchContext] = field(default_factory=list)

    def decide(self, active: Assessed, challenger: Assessed) -> Switch:
        return Switch(False, "never")

    def decide_in(self, active: Assessed, challenger: Assessed, ctx: SwitchContext) -> Switch:
        self.seen.append(ctx)
        return Switch(False, "never, in context")


def test_guarded_switches_on_the_guard_and_otherwise_asks_its_rule() -> None:
    inner = Never()
    rule = Guarded(inner)
    assert isinstance(rule, ContextualSwitching)
    assert rule.decide_in(ACTIVE, option("tight", work=60, due=70), ctx()).switch
    kept = rule.decide_in(ACTIVE, option("fine", work=60, due=200), ctx(progress=0.3))
    assert (kept.switch, kept.reason) == (False, "never, in context")
    assert inner.seen[0].progress == 0.3
    assert rule.decide(ACTIVE, option("fine", work=60, due=200)).reason == "never"


# ------------------------------------------------------------- DiscreteInformed

# Less slack than the active goal, but not threatened (slack 2 h 20 min).
LESS_SLACK = option("less slack", work=60, due=200)


def test_low_threshold_early_in_the_step_lets_less_slack_interrupt() -> None:
    made = DiscreteInformed().decide_in(ACTIVE, LESS_SLACK, ctx(LESS_SLACK, progress=0.2))
    assert made.switch
    assert "threshold low: progress 0.20" in made.reason


def test_high_threshold_late_in_the_step_keeps_the_active_goal() -> None:
    made = DiscreteInformed().decide_in(ACTIVE, LESS_SLACK, ctx(LESS_SLACK, progress=0.6))
    assert not made.switch
    assert "threshold high: progress 0.60" in made.reason


def test_another_threatened_objective_lowers_the_threshold() -> None:
    threatened = option("threatened", work=60, due=80)  # 20 minutes of slack: threatened
    made = DiscreteInformed().decide_in(
        ACTIVE, LESS_SLACK, ctx(LESS_SLACK, threatened, progress=0.9)
    )
    assert made.switch
    assert "threatened: threatened" in made.reason


def test_without_progress_the_threshold_is_low() -> None:
    assert DiscreteInformed().decide_in(ACTIVE, LESS_SLACK, ctx(LESS_SLACK)).switch
    assert DiscreteInformed().decide(ACTIVE, LESS_SLACK).switch


def test_the_guard_overrides_a_high_threshold() -> None:
    tight = option("tight", work=60, due=70)
    assert DiscreteInformed().decide_in(ACTIVE, tight, ctx(tight, progress=0.9)).switch


# ---------------------------------------------------------------- GradedSwitching

RULE = GradedSwitching()


@pytest.mark.parametrize(
    ("progress", "arousal", "expected"),
    [
        (0.0, 0.0, 0.15),
        (0.5, 0.4, 0.15 + 0.15 - 0.10),
        (1.0, 0.0, 0.45),
        (0.0, 1.0, 0.0),  # clipped at theta_min
        (None, 0.0, 0.15),  # unknown progress counts as 0
    ],
)
def test_the_threshold(progress: float | None, arousal: float, expected: float) -> None:
    assert RULE.threshold(progress, arousal) == pytest.approx(expected)


def test_the_threshold_is_clipped_at_its_maximum() -> None:
    rule = GradedSwitching(GradedParams(theta_0=0.4, theta_p=0.3))
    assert rule.threshold(1.0, 0.0) == pytest.approx(0.5)


# A challenger 0.17 ahead of the active goal: pressure 0.6, urgency about 0.17.
AHEAD = option("ahead", work=60, due=100)


def test_a_lead_above_the_threshold_switches() -> None:
    made = RULE.decide(ACTIVE, AHEAD)  # without context: theta 0.15
    assert made.switch
    assert "ahead by 0.17 > threshold 0.15 (progress unknown, arousal 0.00)" in made.reason


def test_progress_raises_the_threshold_above_the_lead() -> None:
    made = RULE.decide_in(ACTIVE, AHEAD, ctx(AHEAD, progress=0.5))  # theta about 0.26
    assert not made.switch
    assert made.reason.startswith("keeping 'active'")


def test_arousal_counts_every_objective_but_the_active_goals_including_the_challengers() -> None:
    # As declared: A is the highest urgency outside the active goal's objective,
    # so the challenger's own urgency (about 0.17) counts.
    made = RULE.decide_in(ACTIVE, AHEAD, ctx(AHEAD, progress=0.5))
    assert "arousal 0.17" in made.reason
    mine = option("mine", work=60, due=70)
    work = proposal("more of mine", objective_id=ACTIVE.candidate.objective.id)
    same_objective = Assessed(
        Verdict(Candidate(ACTIVE.candidate.objective, proposal=work), mine.verdict.cost),
        mine.urgency,
    )
    made = RULE.decide_in(ACTIVE, AHEAD, ctx(AHEAD, same_objective, progress=0.5))
    assert "arousal 0.17" in made.reason  # the active goal's own objective does not count


def test_another_objectives_urgency_lowers_the_threshold() -> None:
    pressed = option("pressed", work=60, due=70)  # urgency about 0.61
    assert value(pressed, RULE.params).urgency == pytest.approx(0.612, abs=1e-3)
    made = RULE.decide_in(ACTIVE, AHEAD, ctx(AHEAD, pressed, progress=0.5))
    # theta = 0.15 + 0.15 - 0.25 * 0.61 = 0.147, below AHEAD's lead of 0.17
    assert made.switch
    assert "arousal 0.61" in made.reason


def test_priority_and_the_guard_come_first() -> None:
    important = option("important", work=60, priority=2)
    assert RULE.decide_in(ACTIVE, important, ctx(important, progress=1.0)).switch
    tight = option("tight", work=60, due=70)
    assert RULE.decide_in(ACTIVE, tight, ctx(tight, progress=1.0)).switch
    lesser = option("lesser", work=60, due=80)
    above = option("above", work=15, priority=2)
    assert not RULE.decide_in(above, lesser, ctx(lesser)).switch


def test_without_context_it_decides_on_the_base_threshold() -> None:
    assert RULE.decide(ACTIVE, AHEAD).switch  # theta 0.15
