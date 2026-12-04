"""Proposes a correction when results disagree on a fact the deliverable depends on.

Evidence records facts in its ``data``, e.g. ``{"eval_split": "split-a"}``. The
motive watches chosen attributes. When an event brings evidence about one of
them, it gathers every piece of evidence about that attribute under the same
objective; if they disagree, the results can't be combined as they are, so it
proposes reconciling them, citing the conflicting evidence and values.

Example: runs A and B report different ``eval_split`` values, so the comparison
would be invalid. The motive proposes "reconcile eval_split across results".
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from impetus.core.budget import Usage
from impetus.core.ids import ObjectiveId
from impetus.core.lifecycle import GoalState
from impetus.core.records import (
    Event,
    EventKind,
    Evidence,
    Proposal,
    observed_evidence,
)
from impetus.core.snapshot import Snapshot


@dataclass(frozen=True, slots=True)
class EvidenceCheck:
    attributes: frozenset[str]
    """Facts that must agree across results, e.g. ``{"eval_split", "metric"}``."""
    capability: str = "validate"
    estimated_cost: Usage = field(default_factory=Usage)
    name: str = "evidence_check"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.OUTCOME, EventKind.OBSERVATION})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        objective_id = _objective_of(event, snapshot)
        new = _evidence_in(event)
        if objective_id is None or objective_id not in snapshot.objectives:
            return []
        known = [
            e
            for g in snapshot.goals_for(objective_id)
            if g.state is not GoalState.CLOSED
            for e in g.evidence
        ]
        proposals = []
        for attribute in sorted(self.attributes & {k for e in new for k in e.data}):
            about = _unique(e for e in (*known, *new) if attribute in e.data)
            values = _unique(e.data[attribute] for e in about)
            if len(values) > 1:
                proposals.append(self._reconcile(objective_id, attribute, about, values, snapshot))
        return proposals

    def _reconcile(
        self,
        objective_id: ObjectiveId,
        attribute: str,
        about: list[Evidence],
        values: list[object],
        snapshot: Snapshot,
    ) -> Proposal:
        shown = [str(v) for v in values]
        summary = Evidence(
            source=self.name,
            claim=f"results disagree on {attribute}: {', '.join(shown)}",
            observed_at=snapshot.taken_at,
            refs=tuple(shown),
            data={"attribute": attribute, "values": shown},
        )
        unlocks = frozenset().union(
            *(g.unlocks for g in snapshot.goals_for(objective_id) if set(g.evidence) & set(about))
        )
        return Proposal(
            objective_id=objective_id,
            target_outcome=f"reconcile {attribute} across results",
            proposed_by=self.name,
            evidence=(summary, *about),
            success_check=f"every result uses the same {attribute}",
            expected_benefit=f"results can be compared on a common {attribute}",
            required_capability=self.capability,
            estimated_cost=self.estimated_cost,
            unlocks=unlocks,
        )


def _objective_of(event: Event, snapshot: Snapshot) -> ObjectiveId | None:
    if event.goal_id is not None and event.goal_id in snapshot.goals:
        return snapshot.goal(event.goal_id).objective_id
    return event.objective_id


def _evidence_in(event: Event) -> tuple[Evidence, ...]:
    if event.outcome is not None:
        return event.outcome.evidence
    if event.kind is EventKind.OBSERVATION:
        return (observed_evidence(event),)
    return ()


def _unique[T](items: Iterable[T]) -> list[T]:
    seen: list[T] = []
    for item in items:
        if item not in seen:
            seen.append(item)
    return seen
