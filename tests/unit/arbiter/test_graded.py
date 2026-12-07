"""Graded urgency and value (``arbiter.graded``, ``docs/graded-selection.md``)."""

import math
from datetime import timedelta

import pytest

from impetus.arbiter.admission import Verdict
from impetus.arbiter.candidates import Candidate
from impetus.arbiter.graded import (
    GradedParams,
    GradedScorer,
    graded_urgency,
    pressure,
    value,
)
from impetus.arbiter.ranking import Assessed, Scorer, ScoreRanker
from impetus.arbiter.urgency import Urgency, UrgencyEstimator
from impetus.core.budget import Budget, Usage
from impetus.core.ids import ObjectiveId
from tests.factories import NOW, objective, proposal

PARAMS = GradedParams()
ESTIMATOR = UrgencyEstimator()


def option(
    outcome: str,
    *,
    work: float = 60,
    due: float | None = None,
    priority: int = 1,
    unlocks: int = 0,
    credits: float = 1.0,
) -> Assessed:
    """A candidate whose step takes ``work`` minutes, due in ``due`` minutes (or never)."""
    obj = objective(
        id=ObjectiveId(f"obj_{outcome}"),
        priority=priority,
        budget=Budget(limit=Usage(credits=10)),
        deadline=None if due is None else NOW + timedelta(minutes=due),
    )
    cost = Usage(credits=credits, minutes=work)
    work_item = proposal(
        outcome,
        objective_id=obj.id,
        unlocks=frozenset(f"d{i}" for i in range(unlocks)),
        estimated_cost=cost,
    )
    return Assessed(
        Verdict(Candidate(obj, proposal=work_item), cost),
        ESTIMATOR.estimate(obj, cost, NOW),
    )


# --------------------------------------------------------------------- pressure


@pytest.mark.parametrize(
    ("work", "due", "expected"),
    [(60, 120, 0.5), (60, 60, 1.0), (90, 60, 1.5), (0, 60, 0.0)],
)
def test_pressure_is_work_over_time_left(work: float, due: float, expected: float) -> None:
    assert pressure(option("a", work=work, due=due).urgency) == pytest.approx(expected)


def test_pressure_is_unknown_without_a_deadline() -> None:
    assert pressure(option("a", work=60).urgency) is None


def test_pressure_is_infinite_once_the_deadline_has_passed_with_work_left() -> None:
    assert pressure(option("a", work=30, due=-10).urgency) == math.inf


def test_pressure_needs_the_time_left() -> None:
    older = Urgency(option("a", due=60).urgency.threat, timedelta(minutes=0), "x")
    assert pressure(older) is None  # an estimate without left


# ---------------------------------------------------------------------- urgency


def test_urgency_is_half_at_p0() -> None:
    assert graded_urgency(PARAMS.p0, PARAMS) == pytest.approx(0.5)


def test_urgency_rises_with_pressure() -> None:
    values = [graded_urgency(p, PARAMS) for p in (0.0, 0.4, 0.8, 1.2, 2.0)]
    assert values == sorted(values)
    assert len(set(values)) == len(values)
    assert all(0 < v < 1 for v in values)


def test_urgency_is_zero_without_a_deadline_and_one_past_it() -> None:
    assert graded_urgency(None, PARAMS) == 0.0
    assert graded_urgency(math.inf, PARAMS) == 1.0


def test_a_steeper_curve_separates_pressures_more() -> None:
    gentle, steep = GradedParams(k=2), GradedParams(k=16)

    def gap(params: GradedParams) -> float:
        return graded_urgency(1.0, params) - graded_urgency(0.6, params)

    assert gap(steep) > gap(gentle)


def test_parameters_are_checked() -> None:
    with pytest.raises(ValueError, match="k must be positive"):
        GradedParams(k=0)
    with pytest.raises(ValueError, match="theta_min"):
        GradedParams(theta_min=0.6, theta_max=0.5)


# ------------------------------------------------------------------------ value


def test_value_combines_urgency_unlocks_and_cost() -> None:
    assessed = option("a", work=60, due=75, unlocks=2, credits=1.0)
    valued = value(assessed, PARAMS)
    p = 60 / 75
    u = 1 / (1 + math.exp(-8 * (p - 0.8)))
    assert valued.pressure == pytest.approx(p)
    assert valued.urgency == pytest.approx(u)
    assert valued.unlocks == 2
    assert valued.cost == pytest.approx(0.1)
    assert valued.value == pytest.approx(1.0 * u + 0.1 * 2 - 0.2 * 0.1)
    assert "urgency 0.50 (pressure 0.80)" in valued.describe()


def test_without_a_deadline_only_unlocks_and_cost_count() -> None:
    valued = value(option("a", unlocks=3, credits=2.0), PARAMS)
    assert valued.urgency == 0.0
    assert valued.value == pytest.approx(0.1 * 3 - 0.2 * 0.2)
    assert "pressure none" in valued.describe()


# ------------------------------------------------------------------ the scorer


def test_the_scorer_plugs_into_the_score_ranker() -> None:
    scorer = GradedScorer()
    assert isinstance(scorer, Scorer)
    pressed = option("pressed", work=60, due=70)
    relaxed = option("relaxed", work=60, due=600)
    ranked = ScoreRanker(scorer).rank([relaxed, pressed])
    assert [a.candidate.outcome for a in ranked] == ["pressed", "relaxed"]
    assert scorer.score(pressed).reason.startswith("value ")


def test_priority_still_ranks_first() -> None:
    important = option("important", work=60, priority=2)
    pressed = option("pressed", work=60, due=70)
    ranked = ScoreRanker(GradedScorer()).rank([pressed, important])
    assert [a.candidate.outcome for a in ranked] == ["important", "pressed"]
