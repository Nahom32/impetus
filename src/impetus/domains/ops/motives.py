"""Reasons the on-call engineer agent acts.

- ``ShipFeature``: a request to ship the feature proposes implementing it.
- ``FeatureProgress``: each finished step proposes the next: tests after the
  implementation, a review after the tests, a deploy after an approved review.
- ``RespondToAlert``: an alert proposes triaging it. A duplicate page for the
  same outage proposes the same triage, which folds into the one already open
  or done, so it never causes duplicate work.
- ``IncidentProgress``: a triage proposes mitigating, a mitigation proposes
  verifying the service, and a verified repeat outage proposes analysing its
  root cause.
- ``HealthReport``: monitoring reporting the service healthy again proposes
  verifying it, whatever is still running.

The progress motives re-propose every step that has not been done on each
finished outcome, so a step the budget cannot cover is raised again in the
round where the stopping rule decides, and is seen as the remaining path.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from impetus.core.budget import Usage
from impetus.core.ids import ObjectiveId
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.records import Event, EventKind, Evidence, Proposal, observed_findings
from impetus.core.snapshot import Snapshot
from impetus.domains.ops.checks import is_repeat
from impetus.domains.ops.settings import (
    DEPLOY,
    FEATURE,
    IMPLEMENT,
    MITIGATE,
    REVIEW,
    ROOT_CAUSE,
    SERVICE,
    TESTS,
    TRIAGE,
    VERIFY,
    Settings,
    finding,
)


def _known(snapshot: Snapshot, objective_id: ObjectiveId, outcome: str) -> bool:
    """Whether ``outcome`` is planned, done, or has failed for good."""
    return any(
        g.target_outcome == outcome
        and (g.state is not GoalState.CLOSED or g.closure_reason is ClosureReason.FAILED)
        for g in snapshot.goals_for(objective_id)
    )


def _done(
    snapshot: Snapshot, objective_id: ObjectiveId, outcome: str
) -> tuple[Evidence, ...] | None:
    """The evidence of a satisfied goal for ``outcome``, or ``None`` if it is not done."""
    for g in snapshot.goals_for(objective_id):
        if g.target_outcome == outcome and g.state is GoalState.SATISFIED:
            return g.evidence
    return None


@dataclass(frozen=True, slots=True)
class _Step:
    outcome: str
    capability: str
    success_check: str
    benefit: str
    deliverable: str


def _proposal(
    by: str, objective_id: ObjectiveId, step: _Step, cost: Usage, evidence: tuple[Evidence, ...]
) -> Proposal:
    return Proposal(
        objective_id=objective_id,
        target_outcome=step.outcome,
        proposed_by=by,
        evidence=evidence,
        success_check=step.success_check,
        expected_benefit=step.benefit,
        required_capability=step.capability,
        estimated_cost=cost,
        unlocks=frozenset({step.deliverable}),
    )


def _because(event: Event, before: str, done: tuple[Evidence, ...]) -> tuple[Evidence, ...]:
    """What a next step cites: the earlier step being done, and its latest finding."""
    finished = Evidence(
        source=event.provenance.source, claim=f"{before} is done", observed_at=event.occurred_at
    )
    return (finished, *done[-1:])


def _finished_objective(event: Event, snapshot: Snapshot) -> ObjectiveId | None:
    outcome = event.outcome
    goal = snapshot.goals.get(outcome.goal_id) if outcome else None
    if outcome is None or goal is None or not outcome.is_final:
        return None
    return goal.objective_id


def _steps(settings: Settings) -> dict[str, tuple[_Step, Usage]]:
    return {
        IMPLEMENT: (
            _Step(
                IMPLEMENT,
                "implement",
                "the feature's code is written",
                "the feature exists",
                FEATURE,
            ),
            settings.implement_cost,
        ),
        TESTS: (
            _Step(
                TESTS,
                "write_tests",
                "the feature has passing tests",
                "the change can be reviewed",
                FEATURE,
            ),
            settings.tests_cost,
        ),
        REVIEW: (
            _Step(
                REVIEW,
                "request_review",
                "a reviewer approved the change",
                "the change can ship",
                FEATURE,
            ),
            settings.review_cost,
        ),
        DEPLOY: (
            _Step(
                DEPLOY, "deploy", "the feature is in production", "users have the feature", FEATURE
            ),
            settings.deploy_cost,
        ),
        TRIAGE: (
            _Step(
                TRIAGE, "triage", "the alert's cause is known", "the outage can be fixed", SERVICE
            ),
            settings.triage_cost,
        ),
        MITIGATE: (
            _Step(
                MITIGATE,
                "mitigate",
                "the rollback is done",
                "users are no longer affected",
                SERVICE,
            ),
            settings.mitigate_cost,
        ),
        VERIFY: (
            _Step(
                VERIFY, "verify", "the service is healthy", "the incident can be closed", SERVICE
            ),
            settings.verify_cost,
        ),
        ROOT_CAUSE: (
            _Step(
                ROOT_CAUSE,
                "analyse_root_cause",
                "the repeat outage's root cause is known",
                "it does not happen again",
                SERVICE,
            ),
            settings.root_cause_cost,
        ),
    }


@dataclass(frozen=True, slots=True)
class ShipFeature:
    settings: Settings
    name: str = "ship_feature"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.USER_REQUEST})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        objective_id = event.objective_id
        if objective_id is None or objective_id not in snapshot.objectives:
            return []
        if _known(snapshot, objective_id, IMPLEMENT):
            return []
        request = Evidence(
            source=event.provenance.source,
            claim=str(event.payload.get("text", "ship the feature")),
            observed_at=event.occurred_at,
        )
        step, cost = _steps(self.settings)[IMPLEMENT]
        return [_proposal(self.name, objective_id, step, cost, (request,))]


@dataclass(frozen=True, slots=True)
class FeatureProgress:
    settings: Settings
    name: str = "feature_progress"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.OUTCOME})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        objective_id = _finished_objective(event, snapshot)
        if objective_id is None:
            return []
        steps = _steps(self.settings)
        made = []
        for before, after in ((IMPLEMENT, TESTS), (TESTS, REVIEW), (REVIEW, DEPLOY)):
            done = _done(snapshot, objective_id, before)
            if done is None or _known(snapshot, objective_id, after):
                continue
            if after == DEPLOY and not any(e.data.get("approved") is True for e in done):
                continue  # only an approved change ships
            step, cost = steps[after]
            made.append(
                _proposal(self.name, objective_id, step, cost, _because(event, before, done))
            )
        return made


@dataclass(frozen=True, slots=True)
class RespondToAlert:
    settings: Settings
    name: str = "respond_to_alert"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.OBSERVATION})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        objective_id = event.objective_id
        if objective_id is None or objective_id not in snapshot.objectives:
            return []
        alert = next((e for e in observed_findings(event) if "alert" in e.data), None)
        if alert is None:
            return []
        if any(
            g.target_outcome == TRIAGE and g.state is GoalState.SATISFIED
            for g in snapshot.goals_for(objective_id)
        ):
            return []  # already triaged: a later page for it changes nothing
        step, cost = _steps(self.settings)[TRIAGE]
        return [_proposal(self.name, objective_id, step, cost, (alert,))]


@dataclass(frozen=True, slots=True)
class IncidentProgress:
    settings: Settings
    name: str = "incident_progress"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.OUTCOME})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        objective_id = _finished_objective(event, snapshot)
        if objective_id is None:
            return []
        steps = _steps(self.settings)
        made = []
        for before, after in ((TRIAGE, MITIGATE), (MITIGATE, VERIFY)):
            done = _done(snapshot, objective_id, before)
            if done is not None and not _known(snapshot, objective_id, after):
                step, cost = steps[after]
                made.append(
                    _proposal(self.name, objective_id, step, cost, _because(event, before, done))
                )
        verified = _done(snapshot, objective_id, VERIFY)
        objective = snapshot.objectives[objective_id]
        if (
            verified is not None
            and is_repeat(snapshot, objective)
            and not _known(snapshot, objective_id, ROOT_CAUSE)
        ):
            step, cost = steps[ROOT_CAUSE]
            evidence = _because(event, VERIFY, verified)
            made.append(_proposal(self.name, objective_id, step, cost, evidence))
        return made


@dataclass(frozen=True, slots=True)
class HealthReport:
    settings: Settings
    name: str = "health_report"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.OBSERVATION})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        objective_id = event.objective_id
        if objective_id is None or objective_id not in snapshot.objectives:
            return []
        healthy = next((e for e in observed_findings(event) if e.data.get("healthy") is True), None)
        if healthy is None or _known(snapshot, objective_id, VERIFY):
            return []
        if not any(g.target_outcome == TRIAGE for g in snapshot.goals_for(objective_id)):
            return []  # no incident to close
        step, cost = _steps(self.settings)[VERIFY]
        return [_proposal(self.name, objective_id, step, cost, (healthy,))]


__all__ = [
    "FeatureProgress",
    "HealthReport",
    "IncidentProgress",
    "RespondToAlert",
    "ShipFeature",
    "finding",
]
