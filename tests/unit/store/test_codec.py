from datetime import timedelta, timezone
from typing import Any

import pytest

from impetus.core.budget import Allowance, Budget, Usage
from impetus.core.ids import AttemptId, DedupKey, EventId, GoalId, JobId, ObjectiveId
from impetus.core.records import (
    Alternative,
    Conclusion,
    ConclusionKind,
    Event,
    EventKind,
    Objective,
    Outcome,
    OutcomeStatus,
    Provenance,
    WakeAt,
    WakeCondition,
    WakeOnEvent,
    WakeOnGoal,
    WakeOnJob,
)
from impetus.store import codec
from tests.factories import NOW, evidence, objective


def roundtrip_json(value: object) -> Any:
    """Pass through text, as the database does."""
    return codec.loads(codec.dumps(value))


def test_usage_and_budget() -> None:
    budget = Budget(limit=Usage(usd=10), spent=Usage(usd=0.1), reserved=Usage(gpu_hours=2))
    assert codec.decode_budget(roundtrip_json(codec.encode_budget(budget))) == budget


def test_allowance() -> None:
    allowance = Allowance(goal_id=GoalId("g"), amount=Usage(usd=1.25))
    assert codec.decode_allowance(roundtrip_json(codec.encode_allowance(allowance))) == allowance


def test_evidence() -> None:
    ev = evidence(refs=("split-A", "split-B"), data={"n": 3, "nested": {"ok": True}})
    decoded = codec.decode_evidence(roundtrip_json(codec.encode_evidence(ev)))
    assert decoded == ev
    assert dict(decoded.data) == {"n": 3, "nested": {"ok": True}}


def test_timestamps_keep_offset() -> None:
    plus_three = NOW.astimezone(timezone(timedelta(hours=3)))
    assert codec.decode_time(codec.encode_time(plus_three)).utcoffset() == timedelta(hours=3)


def test_plain_event() -> None:
    event = Event(
        id=EventId("evt_1"),
        kind=EventKind.USER_REQUEST,
        occurred_at=NOW,
        provenance=Provenance(source="cli", received_at=NOW, external_ref="msg-9"),
        objective_id=ObjectiveId("obj"),
        payload={"text": "compare the explainers"},
    )
    assert codec.decode_event(roundtrip_json(codec.encode_event(event))) == event


def test_outcome_event() -> None:
    outcome = Outcome(
        goal_id=GoalId("g"),
        attempt_id=AttemptId("g/attempt-1"),
        status=OutcomeStatus.SUCCEEDED,
        job_id=JobId("job_7"),
        evidence=(evidence(),),
        artifacts=("runs/7/metrics.json",),
        usage=Usage(gpu_hours=1.5),
    )
    event = Event(
        id=EventId("evt_2"),
        kind=EventKind.OUTCOME,
        occurred_at=NOW,
        provenance=Provenance(source="executor", received_at=NOW),
        outcome=outcome,
    )
    assert codec.decode_event(roundtrip_json(codec.encode_event(event))) == event


@pytest.mark.parametrize(
    "obj",
    [
        objective(),
        objective(deadline=NOW + timedelta(hours=1), permitted_capabilities=frozenset({"a"})),
        objective(
            conclusion=Conclusion(
                kind=ConclusionKind.PARTIAL,
                at=NOW,
                note="delivered the comparable subset",
                unresolved=("run C uses another split; a rerun needs 4 gpu_hours",),
            )
        ),
    ],
)
def test_objective(obj: Objective) -> None:
    encoded = codec.encode_objective(obj)
    assert codec.decode_objective(roundtrip_json(encoded)) == obj


def test_objectives_saved_before_conclusions_decode_as_open() -> None:
    encoded = codec.encode_objective(objective())
    del encoded["conclusion"]
    assert codec.decode_objective(encoded).conclusion is None


@pytest.mark.parametrize(
    "condition",
    [
        WakeOnJob(JobId("job_1")),
        WakeOnGoal(GoalId("g")),
        WakeAt(NOW),
        WakeOnEvent(EventKind.USER_REQUEST),
    ],
)
def test_wake_conditions(condition: WakeCondition) -> None:
    encoded = roundtrip_json(codec.encode_wake_condition(condition))
    assert codec.decode_wake_condition(encoded) == condition


def test_unknown_wake_condition() -> None:
    with pytest.raises(codec.CodecError, match="unknown wake condition"):
        codec.decode_wake_condition({"type": "moon"})


def test_budgets_and_alternatives() -> None:
    budgets = {ObjectiveId("o"): Budget(limit=Usage(usd=1))}
    assert codec.decode_budgets(roundtrip_json(codec.encode_budgets(budgets))) == budgets
    alt = Alternative(
        subject=DedupKey("dk_1"), selected=False, reason="out of budget", eligible=False
    )
    assert codec.decode_alternative(roundtrip_json(codec.encode_alternative(alt))) == alt


def test_alternatives_recorded_before_eligibility_default_to_eligible() -> None:
    old = {"subject": "dk_1", "selected": False, "reason": "ranked lower"}
    assert codec.decode_alternative(old).eligible


def test_non_json_data_refused() -> None:
    with pytest.raises(codec.CodecError, match="not JSON-serializable"):
        codec.encode_evidence(evidence(data={"when": NOW}))


def test_nan_refused() -> None:
    with pytest.raises(codec.CodecError):
        codec.dumps({"x": float("nan")})


def test_dumps_is_canonical() -> None:
    assert codec.dumps({"b": 1, "a": [1, 2]}) == '{"a":[1,2],"b":1}'
