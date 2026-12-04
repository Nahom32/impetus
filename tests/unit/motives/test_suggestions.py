from typing import Any

import pytest

from impetus.core.budget import Usage
from impetus.core.ids import EventId, ObjectiveId
from impetus.core.protocols import Motive
from impetus.core.records import Event, EventKind, Finding, Interpretation, Provenance
from impetus.events.sources.interpretation import Interpreted, normalize
from impetus.motives.builtin.suggestions import SUGGESTION_TASK, ModelSuggestions
from tests.factories import NOW, OBJ, snapshot

MOTIVE = ModelSuggestions()
REQUEST = Event(
    id=EventId("evt_req"),
    kind=EventKind.USER_REQUEST,
    occurred_at=NOW,
    provenance=Provenance(source="user", received_at=NOW),
    objective_id=OBJ,
    payload={"principal": "ana", "text": "also compare GraphMask"},
)
SUGGESTION: dict[str, Any] = {
    "outcome": "run explainer GraphMask",
    "capability": "run_explainer",
    "success_check": "GraphMask results are in the table",
    "benefit": "the user asked for it",
    "cost": {"gpu_hours": 4},
    "unlocks": ["comparison table"],
}


def interpreted(*findings: Finding, source: Event = REQUEST) -> Event:
    result = Interpretation(interpreter="suggest", version="1", findings=findings)
    return normalize(Interpreted(source=source, interpretation=result), received_at=NOW)


def suggested(confidence: float = 0.9, **changes: Any) -> Finding:
    return Finding(
        claim="user asks to add GraphMask",
        refs=("graphmask",),
        data={"proposal": {**SUGGESTION, **changes}},
        confidence=confidence,
    )


def test_is_a_motive_reading_observations() -> None:
    assert isinstance(MOTIVE, Motive)
    assert MOTIVE.subscriptions == {EventKind.OBSERVATION}
    assert '"proposal"' in SUGGESTION_TASK


def test_suggestion_becomes_a_proposal() -> None:
    [p] = MOTIVE.propose(interpreted(suggested()), snapshot())
    assert p.objective_id == OBJ
    assert p.target_outcome == "run explainer GraphMask"
    assert p.required_capability == "run_explainer"
    assert p.success_check == "GraphMask results are in the table"
    assert p.expected_benefit == "the user asked for it"
    assert p.estimated_cost == Usage(gpu_hours=4)
    assert p.unlocks == {"comparison table"}
    assert p.proposed_by == "model_suggestions"
    [ev] = p.evidence
    assert ev.source == "interpreter:suggest"
    assert ev.claim == "user asks to add GraphMask"
    assert ev.refs == ("evt_req", "graphmask")
    assert ev.data["confidence"] == 0.9


def test_optional_fields_default() -> None:
    minimal = {k: SUGGESTION[k] for k in ("outcome", "capability", "success_check")}
    finding = Finding(claim="x", data={"proposal": minimal})
    [p] = MOTIVE.propose(interpreted(finding), snapshot())
    assert p.estimated_cost == Usage()
    assert p.unlocks == frozenset()
    assert p.expected_benefit == ""


def test_several_suggestions() -> None:
    other = suggested(outcome="search for more explainers", capability="paper_search")
    assert len(MOTIVE.propose(interpreted(suggested(), other), snapshot())) == 2


def test_low_confidence_suggestions_are_ignored() -> None:
    assert MOTIVE.propose(interpreted(suggested(confidence=0.3)), snapshot()) == []


@pytest.mark.parametrize(
    "changes",
    [
        {"outcome": None},
        {"capability": 3},
        {"success_check": ""},
        {"cost": {"gpu_hours": "lots"}},
        {"cost": {"gpu_hours": -1}},
        {"cost": "cheap"},
        {"unlocks": "table"},
    ],
)
def test_malformed_suggestions_are_ignored(changes: dict[str, Any]) -> None:
    assert MOTIVE.propose(interpreted(suggested(**changes)), snapshot()) == []


def test_findings_without_suggestions_are_ignored() -> None:
    assert MOTIVE.propose(interpreted(Finding(claim="mentions GraphMask")), snapshot()) == []


def test_plain_observations_are_ignored() -> None:
    plain = Event(
        id=EventId("evt_obs"),
        kind=EventKind.OBSERVATION,
        occurred_at=NOW,
        provenance=Provenance(source="monitor", received_at=NOW),
        objective_id=OBJ,
        payload={"claim": "disk full"},
    )
    assert MOTIVE.propose(plain, snapshot()) == []


def test_needs_a_known_objective() -> None:
    elsewhere = Event(
        id=EventId("evt_req2"),
        kind=EventKind.USER_REQUEST,
        occurred_at=NOW,
        provenance=Provenance(source="user", received_at=NOW),
        objective_id=ObjectiveId("obj_gone"),
        payload={"text": "x"},
    )
    assert MOTIVE.propose(interpreted(suggested(), source=elsewhere), snapshot()) == []
