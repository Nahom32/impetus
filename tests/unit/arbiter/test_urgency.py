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
        (0, 20, Threat.THREATENED, 20, "is due in 20 min"),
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


def test_remaining_work_longer_than_the_next_step_sets_the_threat() -> None:
    # the next step alone (60 min, due in 2 h) has an hour of slack; the
    # objective's 105 minutes of remaining work leave 15
    step = Usage(minutes=60)
    alone = ESTIMATOR.estimate(due_in(120), step, NOW)
    assert (alone.threat, alone.slack) == (Threat.NONE, timedelta(minutes=60))
    whole = ESTIMATOR.estimate(due_in(120), step, NOW, remaining=timedelta(minutes=105))
    assert (whole.threat, whole.slack) == (Threat.THREATENED, timedelta(minutes=15))


def test_remaining_work_shorter_than_the_step_changes_nothing() -> None:
    step = Usage(minutes=60)
    shorter = ESTIMATOR.estimate(due_in(120), step, NOW, remaining=timedelta(minutes=10))
    assert shorter == ESTIMATOR.estimate(due_in(120), step, NOW)


def test_urgency_records_the_step_on_its_own() -> None:
    step = Usage(minutes=60)
    assert ESTIMATOR.estimate(objective(), step, NOW).step == timedelta(minutes=60)
    whole = ESTIMATOR.estimate(due_in(120), step, NOW, remaining=timedelta(minutes=105))
    assert whole.step == timedelta(minutes=60)


@pytest.mark.parametrize(("work", "due"), [(45, 60), (45, 76), (90, 60), (0, 20), (0, 120)])
def test_urgency_records_the_time_left_to_the_deadline(work: float, due: float) -> None:
    urgency = ESTIMATOR.estimate(due_in(due), Usage(minutes=work), NOW)
    assert urgency.left == timedelta(minutes=due)
    assert urgency.slack is not None
    assert urgency.left - urgency.slack == timedelta(minutes=work)  # the work judged


def test_time_left_is_unknown_without_a_deadline() -> None:
    assert ESTIMATOR.estimate(objective(), Usage(minutes=60), NOW).left is None


def test_time_left_gives_the_remaining_work_it_was_judged_against() -> None:
    whole = ESTIMATOR.estimate(
        due_in(120), Usage(minutes=60), NOW, remaining=timedelta(minutes=105)
    )
    assert whole.left == timedelta(minutes=120)
    assert whole.slack is not None
    assert whole.left - whole.slack == timedelta(minutes=105)
