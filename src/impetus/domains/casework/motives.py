"""Reasons the paralegal agent acts.

- ``Request``: a request for a piece of work proposes its first step.
- ``CaseProgress``: each finished step proposes the next.
"""

import itertools
from collections.abc import Sequence
from dataclasses import dataclass

from impetus.core.ids import ObjectiveId
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.records import Event, EventKind, Evidence, Proposal
from impetus.core.snapshot import Snapshot
from impetus.domains.casework.settings import DONE, Settings, kind_of, steps
from impetus.domains.casework.skills import capability


def _known(snapshot: Snapshot, objective_id: ObjectiveId, outcome: str) -> bool:
    """Whether ``outcome`` is planned, done, or has failed for good."""
    return any(
        g.target_outcome == outcome
        and (g.state is not GoalState.CLOSED or g.closure_reason is ClosureReason.FAILED)
        for g in snapshot.goals_for(objective_id)
    )


def _proposal(
    by: str,
    settings: Settings,
    objective_id: ObjectiveId,
    outcome: str,
    evidence: tuple[Evidence, ...],
) -> Proposal:
    return Proposal(
        objective_id=objective_id,
        target_outcome=outcome,
        proposed_by=by,
        evidence=evidence,
        success_check=f"{outcome}: done",
        expected_benefit="the client's matter moves forward",
        required_capability=capability(outcome),
        estimated_cost=settings.costs[outcome],
        unlocks=frozenset({DONE}),
    )


@dataclass(frozen=True, slots=True)
class Request:
    settings: Settings
    name: str = "request"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.USER_REQUEST})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        objective_id = event.objective_id
        if objective_id is None or objective_id not in snapshot.objectives:
            return []
        kind = kind_of(snapshot.objectives[objective_id])
        if kind is None:
            return []
        first = steps(kind)[0]
        if _known(snapshot, objective_id, first):
            return []
        asked = Evidence(
            source=event.provenance.source,
            claim=str(event.payload.get("text", f"prepare the {kind}")),
            observed_at=event.occurred_at,
        )
        return [_proposal(self.name, self.settings, objective_id, first, (asked,))]


@dataclass(frozen=True, slots=True)
class CaseProgress:
    settings: Settings
    name: str = "case_progress"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.OUTCOME})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        outcome = event.outcome
        goal = snapshot.goals.get(outcome.goal_id) if outcome else None
        if outcome is None or goal is None or not outcome.is_final:
            return []
        objective_id = goal.objective_id
        kind = kind_of(snapshot.objectives[objective_id])
        if kind is None:
            return []
        made = []
        for before, after in itertools.pairwise(steps(kind)):
            done = next(
                (
                    g
                    for g in snapshot.goals_for(objective_id)
                    if g.target_outcome == before and g.state is GoalState.SATISFIED
                ),
                None,
            )
            if done is None or _known(snapshot, objective_id, after):
                continue
            finished = Evidence(
                source=event.provenance.source,
                claim=f"{before} is done",
                observed_at=event.occurred_at,
            )
            evidence = (finished, *done.evidence[-1:])
            made.append(_proposal(self.name, self.settings, objective_id, after, evidence))
        return made


__all__ = ["CaseProgress", "Request"]
