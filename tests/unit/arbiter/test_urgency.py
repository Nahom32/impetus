from datetime import timedelta

import pytest

from impetus.arbiter.urgency import Threat, UrgencyEstimator, span
from impetus.core.budget import Usage
from impetus.core.records import Objective
from tests.factories import NOW, objective

ESTIMATOR = UrgencyEstimator(margin=timedelta(minutes=30))


def due_in(minutes: float) -> Objective:
    return objective(deadline=NOW + timedelta(minutes=minutes))


@pytest.mark.parametrize(
    ("work", "due", "threat", "slack", "consequence"),
    [
        (
            45,
            60,
            Threat.THREATENED,
            15,
            "takes 45 min and the deadline is in 1 h;"
            " delaying it by more than 15 min jeopardizes delivery",
        ),
        (45, 75, Threat.THREATENED, 30, None),
        (45, 76, Threat.NONE, 31, "takes 45 min, 1 h 16 min to the deadline"),
        (
            90,
            60,
            Threat.CRITICAL,
            -30,
            "takes 1 h 30 min but only 1 h remain before the deadline; it cannot finish in time",
        ),
        (0, 20, Threat.THREATENED, 20, "the deadline is in 20 min"),
        (0, 120, Threat.NONE, 120, "2 h to the deadline"),
    ],
)
def test_threat_and_consequence(
    work: float, due: float, threat: Threat, slack: float, consequence: str | None
) -> None:
    urgency = ESTIMATOR.estimate(due_in(due), Usage(minutes=work), NOW)
    assert urgency.threat is threat
    assert urgency.slack == timedelta(minutes=slack)
    if consequence is not None:
        assert urgency.consequence == consequence


def test_no_deadline() -> None:
    urgency = ESTIMATOR.estimate(objective(), Usage(minutes=600), NOW)
    assert urgency.threat is Threat.NONE
    assert urgency.slack is None
    assert urgency.consequence == "no deadline"


def test_duration_resource_is_configurable() -> None:
    hours = UrgencyEstimator(duration_resource="wall_minutes")
    urgency = hours.estimate(due_in(60), Usage(wall_minutes=50, minutes=1), NOW)
    assert urgency.threat is Threat.THREATENED
    assert urgency.slack == timedelta(minutes=10)


def test_threats_order_for_ranking() -> None:
    assert Threat.THREATENED > Threat.CRITICAL > Threat.NONE


@pytest.mark.parametrize(
    ("minutes", "text"),
    [
        (0, "0 min"),
        (45, "45 min"),
        (60, "1 h"),
        (125, "2 h 5 min"),
        (1440, "1 day"),
        (3 * 1440 + 120, "3 days 2 h"),
        (-5, "0 min"),
    ],
)
def test_span(minutes: int, text: str) -> None:
    assert span(timedelta(minutes=minutes)) == text
