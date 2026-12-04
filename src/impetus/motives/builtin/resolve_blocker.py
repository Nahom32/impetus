"""Proposes work to unblock a goal that cannot make progress.

Two kinds of event reveal a blocker:

- an attempt at an open goal fails;
- an observation reports that it blocks an open goal, by naming the goal in
  ``data["blocks"]``.

Either way the motive proposes "unblock <goal outcome>" under the goal's
objective. Repeated failures and reports for the same goal therefore merge into
one proposal, and into one goal once adopted, collecting all the evidence.
Goals that are themselves unblocking work are not unblocked in turn, so a
failing fix cannot start an endless chain.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field

from impetus.core.budget import Usage
from impetus.core.ids import GoalId
from impetus.core.lifecycle import OPEN_STATES
from impetus.core.records import (
    Event,
    EventKind,
    Evidence,
    Goal,
    OutcomeStatus,
    Proposal,
    observed_evidence,
)
from impetus.core.snapshot import Snapshot

PREFIX = "unblock "


@dataclass(frozen=True, slots=True)
class ResolveBlocker:
    capability: str = "diagnose"
    """The capability that investigates and fixes blockers."""
    estimated_cost: Usage = field(default_factory=Usage)
    name: str = "resolve_blocker"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.OUTCOME, EventKind.OBSERVATION})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        found = self._blocker(event, snapshot)
        if found is None:
            return []
        goal, evidence = found
        if goal.state not in OPEN_STATES or goal.target_outcome.startswith(PREFIX):
            return []
        return [
            Proposal(
                objective_id=goal.objective_id,
                target_outcome=PREFIX + goal.target_outcome,
                proposed_by=self.name,
                evidence=evidence,
                success_check=f"{goal.target_outcome} can make progress again",
                expected_benefit=f"unblocks {goal.target_outcome}",
                required_capability=self.capability,
                estimated_cost=self.estimated_cost,
                unlocks=goal.unlocks,
            )
        ]

    def _blocker(
        self, event: Event, snapshot: Snapshot
    ) -> tuple[Goal, tuple[Evidence, ...]] | None:
        outcome = event.outcome
        if outcome is not None:
            goal = snapshot.goals.get(outcome.goal_id)
            if goal is None or outcome.status is not OutcomeStatus.FAILED:
                return None
            failure = Evidence(
                source=event.provenance.source,
                claim=f"attempt {outcome.attempt_id} at {goal.target_outcome} failed",
                observed_at=event.occurred_at,
                refs=(outcome.attempt_id, *outcome.artifacts),
            )
            return goal, (*outcome.evidence, failure)
        if event.kind is EventKind.OBSERVATION:
            evidence = observed_evidence(event)
            blocked = evidence.data.get("blocks")
            goal = snapshot.goals.get(GoalId(blocked)) if isinstance(blocked, str) else None
            return None if goal is None else (goal, (evidence,))
        return None
