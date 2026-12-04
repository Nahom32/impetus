from impetus.core.ids import EventId
from impetus.core.records import Event, EventKind, Provenance, observed_findings
from tests.factories import NOW, OBJ


def observation(data: dict[str, object]) -> Event:
    return Event(
        id=EventId("evt_1"),
        kind=EventKind.OBSERVATION,
        occurred_at=NOW,
        provenance=Provenance(source="interpreter:model", received_at=NOW),
        objective_id=OBJ,
        payload={"claim": "read the message", "refs": ["evt_0"], "data": data},
    )


def test_a_plain_observation_is_its_own_evidence() -> None:
    [only] = observed_findings(observation({"explainer": "D"}))
    assert only.data["explainer"] == "D"


def test_each_confident_finding_becomes_evidence() -> None:
    event = observation(
        {
            "findings": [
                {
                    "claim": "asks for dark mode",
                    "refs": [],
                    "data": {"feature": "dark mode"},
                    "confidence": 0.9,
                },
                {"claim": "maybe angry", "refs": [], "data": {"mood": "angry"}, "confidence": 0.2},
                {"claim": "", "data": {}},
                "not a finding",
            ]
        }
    )
    summary, feature = observed_findings(event)
    assert summary.claim == "read the message"
    assert (feature.claim, dict(feature.data)) == ("asks for dark mode", {"feature": "dark mode"})
    assert feature.source == "interpreter:model"
    assert len(observed_findings(event, minimum_confidence=0.1)) == 3
