from datetime import timedelta

from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import EventId, GoalId
from impetus.core.records import (
    Event,
    EventKind,
    Finding,
    Interpretation,
    Provenance,
    observed_evidence,
)
from impetus.events.adapter import EventAdapter
from impetus.events.sources.interpretation import (
    Interpreted,
    interpretation_event_id,
    is_interpretation,
)
from tests.factories import NOW, OBJ

SOURCE = Event(
    id=EventId("evt_req"),
    kind=EventKind.USER_REQUEST,
    occurred_at=NOW,
    provenance=Provenance(source="user", received_at=NOW),
    objective_id=OBJ,
    goal_id=GoalId("g"),
    payload={"principal": "ana", "text": "also try the GNNExplainer baseline"},
)
FOUND = Interpretation(
    interpreter="intent",
    version="2",
    model="fake-model-1",
    usage=Usage(model_tokens=40),
    findings=(
        Finding(claim="user asks to add a baseline", refs=("gnnexplainer",), confidence=0.9),
        Finding(claim="baseline is GNNExplainer", refs=("gnnexplainer",), data={"k": [1]}),
    ),
    notes=("answered by llm",),
)


def normalize(result: Interpretation = FOUND, clock: ManualClock | None = None) -> Event:
    return EventAdapter(clock or ManualClock(NOW)).normalize(
        Interpreted(source=SOURCE, interpretation=result)
    )


def test_recorded_as_an_observation_about_the_source() -> None:
    event = normalize()
    assert event.kind is EventKind.OBSERVATION
    assert (event.objective_id, event.goal_id) == (OBJ, GoalId("g"))
    assert event.provenance.source == "interpreter:intent"
    assert event.provenance.external_ref == "evt_req"
    assert is_interpretation(event)


def test_evidence_summarises_findings_and_cites_the_source() -> None:
    ev = observed_evidence(normalize())
    assert ev.source == "interpreter:intent"
    assert ev.claim == "user asks to add a baseline; baseline is GNNExplainer"
    assert ev.refs == ("evt_req", "gnnexplainer")


def test_data_carries_findings_model_and_cost() -> None:
    data = observed_evidence(normalize()).data
    assert data["interpreter"] == "intent"
    assert data["version"] == "2"
    assert data["model"] == "fake-model-1"
    assert data["usage"] == {"model_tokens": 40.0}
    assert data["notes"] == ("answered by llm",)
    findings = data["findings"]
    assert isinstance(findings, tuple)
    first, second = findings
    assert first["confidence"] == 0.9
    assert second["data"] == {"k": (1,)}


def test_id_is_stable_per_interpreter_version_and_source() -> None:
    clock = ManualClock(NOW)
    first = normalize(clock=clock)
    clock.advance(timedelta(minutes=5))
    assert normalize(clock=clock).id == first.id
    assert first.id == interpretation_event_id("intent", "2", SOURCE.id)
    assert first.id != interpretation_event_id("intent", "3", SOURCE.id)
    assert first.id != interpretation_event_id("other", "2", SOURCE.id)


def test_empty_interpretation_is_recorded_without_a_goal() -> None:
    event = normalize(Interpretation(interpreter="intent", version="2"))
    assert event.goal_id is None
    assert event.objective_id == OBJ
    assert observed_evidence(event).claim == "nothing found in evt_req"


def test_ordinary_events_are_not_interpretations() -> None:
    assert not is_interpretation(SOURCE)
