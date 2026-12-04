from datetime import timedelta
from typing import Any

import pytest

from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import AttemptId, GoalId, JobId
from impetus.core.records import EventKind, OutcomeStatus, observed_evidence
from impetus.events.adapter import EventAdapter
from impetus.events.sources.callback import Callback
from impetus.events.sources.cancellation import Cancellation
from impetus.events.sources.observation import Observation
from impetus.events.sources.timer import Timer
from impetus.events.sources.user import UserRequest
from tests.factories import NOW, OBJ, evidence

GOAL = GoalId("goal_a")
ATTEMPT = AttemptId("goal_a/attempt-1")
EARLIER = NOW - timedelta(minutes=5)


@pytest.fixture
def clock() -> ManualClock:
    return ManualClock(NOW)


@pytest.fixture
def adapter(clock: ManualClock) -> EventAdapter:
    return EventAdapter(clock)


def callback(**overrides: Any) -> Callback:
    fields: dict[str, Any] = {
        "goal_id": GOAL,
        "attempt_id": ATTEMPT,
        "status": OutcomeStatus.SUCCEEDED,
        "reported_at": EARLIER,
        "job_id": JobId("job_1"),
        "evidence": (evidence("run finished"),),
        "artifacts": ("results.csv",),
        "usage": Usage(gpu_hours=2),
    }
    return Callback(**(fields | overrides))


# ------------------------------------------------------------------ user


def test_user_request(adapter: EventAdapter) -> None:
    event = adapter.normalize(
        UserRequest(principal="ana", text="compare them", objective_id=OBJ, message_id="m1")
    )
    assert event.kind is EventKind.USER_REQUEST
    assert event.objective_id == OBJ
    assert event.occurred_at == NOW
    assert event.provenance.source == "user"
    assert event.provenance.received_at == NOW
    assert event.provenance.external_ref == "m1"
    assert dict(event.payload) == {"principal": "ana", "text": "compare them"}


def test_user_request_redelivery_keeps_its_id(adapter: EventAdapter, clock: ManualClock) -> None:
    raw = UserRequest(principal="ana", text="stop", message_id="m1")
    first = adapter.normalize(raw)
    clock.advance(timedelta(seconds=30))
    again = adapter.normalize(raw)
    assert again.id == first.id
    assert again.provenance.received_at == NOW + timedelta(seconds=30)


def test_user_request_keyed_on_send_time_without_message_id(adapter: EventAdapter) -> None:
    raw = UserRequest(principal="ana", text="yes", sent_at=EARLIER)
    assert adapter.normalize(raw).id == adapter.normalize(raw).id
    assert adapter.normalize(raw).occurred_at == EARLIER
    later = UserRequest(principal="ana", text="yes", sent_at=NOW)
    assert adapter.normalize(later).id != adapter.normalize(raw).id


def test_user_request_without_identity_is_never_merged(adapter: EventAdapter) -> None:
    raw = UserRequest(principal="ana", text="yes")
    assert adapter.normalize(raw).id != adapter.normalize(raw).id


# ----------------------------------------------------------- observation


def test_observation_round_trips_its_evidence(adapter: EventAdapter) -> None:
    raw = Observation(
        source="split_checker",
        claim="runs use different eval splits",
        observed_at=EARLIER,
        refs=("split-a", "split-b"),
        data={"runs": ["A", "B"]},
        objective_id=OBJ,
        goal_id=GOAL,
    )
    event = adapter.normalize(raw)
    assert event.kind is EventKind.OBSERVATION
    assert (event.objective_id, event.goal_id) == (OBJ, GOAL)
    assert event.provenance.source == "split_checker"
    ev = observed_evidence(event)
    assert ev.source == "split_checker"
    assert ev.claim == raw.claim
    assert ev.observed_at == EARLIER
    assert ev.refs == raw.refs
    assert dict(ev.data) == {"runs": ("A", "B")}


def test_identical_observations_share_an_id(adapter: EventAdapter) -> None:
    raw = Observation(source="monitor", claim="disk full", observed_at=EARLIER)
    assert adapter.normalize(raw).id == adapter.normalize(raw).id
    other = Observation(source="monitor", claim="disk full", observed_at=NOW)
    assert adapter.normalize(other).id != adapter.normalize(raw).id


def test_malformed_observation_fails_at_the_edge(adapter: EventAdapter) -> None:
    with pytest.raises(ValueError, match="claim"):
        adapter.normalize(Observation(source="monitor", claim=" ", observed_at=NOW))


def test_observed_evidence_requires_an_observation(adapter: EventAdapter) -> None:
    event = adapter.normalize(UserRequest(principal="ana", text="hi"))
    with pytest.raises(ValueError, match="not an observation"):
        observed_evidence(event)


# -------------------------------------------------------------- callback


def test_callback_becomes_an_outcome_event(adapter: EventAdapter) -> None:
    event = adapter.normalize(callback(sequence=3))
    assert event.kind is EventKind.OUTCOME
    assert event.goal_id == GOAL
    assert event.occurred_at == EARLIER
    assert event.provenance.source == "executor"
    outcome = event.outcome
    assert outcome is not None
    assert outcome.attempt_id == ATTEMPT
    assert outcome.status is OutcomeStatus.SUCCEEDED
    assert outcome.job_id == JobId("job_1")
    assert outcome.artifacts == ("results.csv",)
    assert outcome.usage == Usage(gpu_hours=2)
    assert dict(event.payload) == {"sequence": 3}


def test_redelivered_callback_keeps_its_id(adapter: EventAdapter, clock: ManualClock) -> None:
    first = adapter.normalize(callback())
    clock.advance(timedelta(minutes=1))
    assert adapter.normalize(callback()).id == first.id


@pytest.mark.parametrize(
    "change",
    [
        {"status": OutcomeStatus.FAILED},
        {"usage": Usage(gpu_hours=3)},
        {"sequence": 2},
        {"attempt_id": AttemptId("goal_a/attempt-2")},
        {"artifacts": ()},
        {"evidence": (evidence("other"),)},
    ],
)
def test_distinct_reports_get_distinct_ids(adapter: EventAdapter, change: dict[str, Any]) -> None:
    assert adapter.normalize(callback(**change)).id != adapter.normalize(callback()).id


def test_callback_report_id_takes_precedence(adapter: EventAdapter) -> None:
    first = adapter.normalize(callback(external_ref="r1"))
    assert adapter.normalize(callback(external_ref="r1", usage=Usage(gpu_hours=9))).id == first.id


# ----------------------------------------------------------------- timer


def test_timer(adapter: EventAdapter) -> None:
    event = adapter.normalize(Timer(name="deadline", fire_at=EARLIER, objective_id=OBJ))
    assert event.kind is EventKind.TIMER
    assert event.occurred_at == EARLIER
    assert event.objective_id == OBJ
    assert dict(event.payload) == {"name": "deadline"}


def test_timer_fires_once_per_name_and_time(adapter: EventAdapter) -> None:
    raw = Timer(name="deadline", fire_at=EARLIER)
    assert adapter.normalize(raw).id == adapter.normalize(raw).id
    assert adapter.normalize(Timer(name="recheck", fire_at=EARLIER)).id != adapter.normalize(raw).id
    assert adapter.normalize(Timer(name="deadline", fire_at=NOW)).id != adapter.normalize(raw).id


# ---------------------------------------------------------- cancellation


def test_cancellation(adapter: EventAdapter) -> None:
    event = adapter.normalize(
        Cancellation(principal="ana", reason="no longer needed", goal_id=GOAL)
    )
    assert event.kind is EventKind.CANCELLATION
    assert event.goal_id == GOAL
    assert dict(event.payload) == {"principal": "ana", "reason": "no longer needed"}


def test_repeated_cancellation_is_one_event(adapter: EventAdapter) -> None:
    first = adapter.normalize(Cancellation(principal="ana", reason="stop", objective_id=OBJ))
    again = adapter.normalize(Cancellation(principal="bo", reason="also stop", objective_id=OBJ))
    assert again.id == first.id


def test_cancellation_needs_a_target() -> None:
    with pytest.raises(ValueError, match="objective or a goal"):
        Cancellation(principal="ana", reason="stop")
