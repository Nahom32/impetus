"""Reasons the support agent acts.

- ``TriageTicket``: a new ticket asks the customer for diagnostic logs and
  searches known issues. Asking for logs is a job that finishes only when the
  customer sends them, so the goal waits on it while other work goes ahead.
- ``OfferWorkaround``: a known issue with a workaround is sent to the customer
  straight away, as a first response, without waiting for the logs.
- ``DiagnoseFromLogs``: once the logs arrive, diagnose the problem from them.
- ``ResolveTicket``: a diagnosis that names a fix proposes sending it; one that
  is inconclusive proposes reproducing the problem in a sandbox, and keeps
  proposing it until it is done, so a reproduction the budget cannot cover is
  seen by the stopping rule.
- ``FeatureRequest``: a customer asking for a feature proposes filing it,
  which needs product approval and is therefore deferred.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from impetus.core.budget import Usage
from impetus.core.ids import ObjectiveId
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.records import Event, EventKind, Evidence, Proposal, observed_findings
from impetus.core.snapshot import Snapshot
from impetus.domains.support.settings import (
    DIAGNOSE,
    FEATURE,
    FIRST_RESPONSE,
    FIX,
    REPRODUCE,
    REQUEST_LOGS,
    RESOLUTION,
    SEARCH,
    WORKAROUND,
    Settings,
    finding,
)


def _known(snapshot: Snapshot, objective_id: ObjectiveId, outcome: str) -> bool:
    """Whether ``outcome`` is planned, done, or has failed: a goal for it exists
    that was not closed, or was closed as failed.

    A goal closes as failed only after its attempts run out, so proposing the
    same outcome again would repeat the failure until the budget runs out. A
    goal closed for another reason (cancelled, expired, delivered partially)
    may be proposed again.
    """
    return any(
        g.target_outcome == outcome
        and (g.state is not GoalState.CLOSED or g.closure_reason is ClosureReason.FAILED)
        for g in snapshot.goals_for(objective_id)
    )


def _proposal(
    by: str,
    objective_id: ObjectiveId,
    outcome: str,
    *,
    capability: str,
    cost: Usage,
    evidence: tuple[Evidence, ...],
    success_check: str,
    benefit: str,
    unlocks: frozenset[str],
) -> Proposal:
    return Proposal(
        objective_id=objective_id,
        target_outcome=outcome,
        proposed_by=by,
        evidence=evidence,
        success_check=success_check,
        expected_benefit=benefit,
        required_capability=capability,
        estimated_cost=cost,
        unlocks=unlocks,
    )


def _finished_goal_objective(event: Event, snapshot: Snapshot) -> ObjectiveId | None:
    outcome = event.outcome
    goal = snapshot.goals.get(outcome.goal_id) if outcome else None
    if outcome is None or goal is None or not outcome.is_final:
        return None
    return goal.objective_id


@dataclass(frozen=True, slots=True)
class TriageTicket:
    settings: Settings
    name: str = "triage_ticket"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.USER_REQUEST})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        objective_id = event.objective_id
        if objective_id is None or objective_id not in snapshot.objectives:
            return []
        report = Evidence(
            source=event.provenance.source,
            claim=str(event.payload.get("text", "ticket opened")),
            observed_at=event.occurred_at,
        )
        made = []
        if not _known(snapshot, objective_id, REQUEST_LOGS):
            made.append(
                _proposal(
                    self.name,
                    objective_id,
                    REQUEST_LOGS,
                    capability="request_logs",
                    cost=self.settings.request_cost,
                    evidence=(report,),
                    success_check="the customer has sent diagnostic logs",
                    benefit="the logs show what actually went wrong",
                    unlocks=frozenset({RESOLUTION}),
                )
            )
        if not _known(snapshot, objective_id, SEARCH):
            made.append(
                _proposal(
                    self.name,
                    objective_id,
                    SEARCH,
                    capability="kb_search",
                    cost=self.settings.search_cost,
                    evidence=(report,),
                    success_check="known issues matching the report have been checked",
                    benefit="a known workaround can unblock the customer quickly",
                    unlocks=frozenset({FIRST_RESPONSE}),
                )
            )
        return made


@dataclass(frozen=True, slots=True)
class OfferWorkaround:
    settings: Settings
    name: str = "offer_workaround"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.OUTCOME})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        objective_id = _finished_goal_objective(event, snapshot)
        if objective_id is None or event.outcome is None:
            return []
        made = []
        for found in event.outcome.evidence:
            issue, workaround = found.data.get("known_issue"), found.data.get("workaround")
            if not isinstance(issue, str) or not isinstance(workaround, str):
                continue
            outcome = WORKAROUND + issue
            if _known(snapshot, objective_id, outcome):
                continue
            made.append(
                _proposal(
                    self.name,
                    objective_id,
                    outcome,
                    capability="reply_customer",
                    cost=self.settings.reply_cost,
                    evidence=(found,),
                    success_check=f"the customer has the workaround: {workaround}",
                    benefit="the customer is unblocked while the cause is found",
                    unlocks=frozenset({FIRST_RESPONSE}),
                )
            )
        return made


@dataclass(frozen=True, slots=True)
class DiagnoseFromLogs:
    settings: Settings
    name: str = "diagnose_from_logs"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.OUTCOME})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        objective_id = _finished_goal_objective(event, snapshot)
        if objective_id is None or event.outcome is None:
            return []
        logs = next((e for e in event.outcome.evidence if "logs" in e.data), None)
        if logs is None or _known(snapshot, objective_id, DIAGNOSE):
            return []
        return [
            _proposal(
                self.name,
                objective_id,
                DIAGNOSE,
                capability="analyze_logs",
                cost=self.settings.diagnose_cost,
                evidence=(logs,),
                success_check="the cause is identified, with a fix or a next step",
                benefit="the problem can be fixed rather than worked around",
                unlocks=frozenset({RESOLUTION}),
            )
        ]


@dataclass(frozen=True, slots=True)
class ResolveTicket:
    settings: Settings
    name: str = "resolve_ticket"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.OUTCOME})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        objective_id = _finished_goal_objective(event, snapshot)
        if objective_id is None:
            return []
        made = []
        for goal in snapshot.goals_for(objective_id):
            if goal.state is not GoalState.SATISFIED or goal.target_outcome not in (
                DIAGNOSE,
                REPRODUCE,
            ):
                continue
            fix = finding(goal, "fix")
            if fix is not None and isinstance(fix.data["fix"], str):
                outcome = FIX + fix.data["fix"]
                if not _known(snapshot, objective_id, outcome):
                    made.append(
                        _proposal(
                            self.name,
                            objective_id,
                            outcome,
                            capability="reply_customer",
                            cost=self.settings.reply_cost,
                            evidence=(fix,),
                            success_check="the customer has the fix",
                            benefit="the ticket is resolved",
                            unlocks=frozenset({RESOLUTION}),
                        )
                    )
            inconclusive = finding(goal, "reproduce")
            if (
                goal.target_outcome == DIAGNOSE
                and fix is None
                and inconclusive is not None
                and not _known(snapshot, objective_id, REPRODUCE)
            ):
                made.append(
                    _proposal(
                        self.name,
                        objective_id,
                        REPRODUCE,
                        capability="reproduce_issue",
                        cost=self.settings.reproduce_cost,
                        evidence=(inconclusive,),
                        success_check="the problem is reproduced and its cause found",
                        benefit="find a cause the logs could not show",
                        unlocks=frozenset({RESOLUTION}),
                    )
                )
        return made


@dataclass(frozen=True, slots=True)
class FeatureRequest:
    settings: Settings
    name: str = "feature_request"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.OBSERVATION})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        objective_id = event.objective_id
        if objective_id is None or objective_id not in snapshot.objectives:
            return []
        found = next(
            (e for e in observed_findings(event) if isinstance(e.data.get("feature"), str)),
            None,
        )
        if found is None:
            return []
        feature = str(found.data["feature"])
        if not feature.strip():
            return []
        outcome = FEATURE + feature
        if _known(snapshot, objective_id, outcome):
            return []
        return [
            _proposal(
                self.name,
                objective_id,
                outcome,
                capability="file_feature_request",
                cost=self.settings.feature_cost,
                evidence=(found,),
                success_check="the product team has the request",
                benefit="the customer's wish is recorded, though it does not resolve the ticket",
                unlocks=frozenset(),
            )
        ]
