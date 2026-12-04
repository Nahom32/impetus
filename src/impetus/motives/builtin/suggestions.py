"""Proposes goals that a language model suggested while interpreting free text.

The model is not called here. A ``ModelInterpreter`` given ``SUGGESTION_TASK``
reads user requests, logs, or abstracts, and its findings are recorded as an
observation, charged to the objective, and reused on replay. This motive turns
the suggestions in those observations into ordinary proposals, so adoption,
admission, and budget stay with the core like any other proposal.

A suggestion is a finding whose ``data["proposal"]`` holds ``outcome``,
``capability``, and ``success_check``, and optionally ``benefit``, ``cost`` (a
usage mapping), and ``unlocks`` (deliverable names). Suggestions that are
malformed, or less confident than ``minimum_confidence``, are ignored.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from impetus.core.budget import Usage
from impetus.core.ids import ObjectiveId
from impetus.core.records import Event, EventKind, Evidence, Proposal, observed_evidence
from impetus.core.snapshot import Snapshot

SUGGESTION_TASK = (
    "Decide whether this text calls for new work toward the objective. For each piece "
    'of work, add a finding whose data has a "proposal" object with: "outcome" (what '
    'should be true when done), "capability" (which skill does it), "success_check" '
    '(how to tell it is done), "benefit" (why it matters), "cost" (e.g. '
    '{"gpu_hours": 1}), and "unlocks" (deliverables it enables).'
)


@dataclass(frozen=True, slots=True)
class ModelSuggestions:
    minimum_confidence: float = 0.5
    name: str = "model_suggestions"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.OBSERVATION})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        objective_id = event.objective_id
        if objective_id is None or objective_id not in snapshot.objectives:
            return []
        summary = observed_evidence(event)
        findings = summary.data.get("findings")
        if not isinstance(findings, tuple):
            return []
        proposals = []
        for finding in findings:
            proposal = self._proposal(objective_id, event, summary, finding)
            if proposal is not None:
                proposals.append(proposal)
        return proposals

    def _proposal(
        self, objective_id: ObjectiveId, event: Event, summary: Evidence, finding: object
    ) -> Proposal | None:
        if not isinstance(finding, Mapping):
            return None
        data = finding.get("data")
        suggestion = data.get("proposal") if isinstance(data, Mapping) else None
        confidence = finding.get("confidence", 0)
        if not isinstance(suggestion, Mapping) or not isinstance(confidence, int | float):
            return None
        if confidence < self.minimum_confidence:
            return None
        try:
            outcome = _text(suggestion, "outcome")
            capability = _text(suggestion, "capability")
            success_check = _text(suggestion, "success_check")
            benefit = str(suggestion.get("benefit", ""))
            cost = Usage({str(k): _number(v) for k, v in _mapping(suggestion, "cost").items()})
            unlocks = frozenset(str(u) for u in _sequence(suggestion, "unlocks"))
            evidence = Evidence(
                source=event.provenance.source,
                claim=str(finding["claim"]),
                observed_at=summary.observed_at,
                refs=(*summary.refs[:1], *(str(r) for r in _sequence(finding, "refs"))),
                data={"confidence": confidence, "suggestion": suggestion},
            )
            return Proposal(
                objective_id=objective_id,
                target_outcome=outcome,
                proposed_by=self.name,
                evidence=(evidence,),
                success_check=success_check,
                expected_benefit=benefit,
                required_capability=capability,
                estimated_cost=cost,
                unlocks=unlocks,
            )
        except (KeyError, TypeError, ValueError):
            return None


def _text(source: Mapping[str, object], key: str) -> str:
    value = source[key]
    if not isinstance(value, str):
        raise TypeError(f"{key} must be text")
    return value


def _mapping(source: Mapping[str, object], key: str) -> Mapping[str, object]:
    value = source.get(key, {})
    if not isinstance(value, Mapping):
        raise TypeError(f"{key} must be a mapping")
    return value


def _sequence(source: Mapping[str, object], key: str) -> tuple[object, ...]:
    value = source.get(key, ())
    if not isinstance(value, tuple):
        raise TypeError(f"{key} must be a list")
    return value


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError("costs must be numbers")
    return float(value)
