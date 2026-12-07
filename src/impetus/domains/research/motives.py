"""Reasons the research agent acts, from the worked example.

- ``PlanComparison``: a request to compare explainers proposes a run for each
  requested explainer that has none yet.
- ``ComparisonProgress``: once two runs have finished and others are still
  running, validate what is there while waiting; once all have finished,
  recheck the comparison with every result.
- ``ExplainerDiscovery``: a search that finds an explainer proposes running it
  if it was requested, and otherwise proposes adding it to the comparison,
  which needs the user's approval and is therefore deferred.
- ``CorrectiveRerun``: a check that finds a result must be redone on another
  split proposes that rerun, and keeps proposing it until it is done.

Disagreeing splits are caught by the built-in ``EvidenceCheck``.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from impetus.core.ids import ObjectiveId
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.records import (
    Event,
    EventKind,
    Evidence,
    OutcomeStatus,
    Proposal,
    observed_findings,
)
from impetus.core.snapshot import Snapshot
from impetus.domains.research.settings import (
    COMPARISON,
    RECHECK,
    VALIDATE,
    Settings,
    explainer_of,
    extend_outcome,
    rerun_outcome,
    result_of,
    run_outcome,
)


def results(
    snapshot: Snapshot, objective_id: ObjectiveId, settings: Settings
) -> dict[str, Evidence]:
    """Each requested explainer's current result: the latest from a finished run
    or rerun."""
    found: dict[str, Evidence] = {}
    for goal in snapshot.goals_for(objective_id):
        name = explainer_of(goal)
        result = result_of(goal, settings.attribute)
        if name is None or result is None or goal.state is not GoalState.SATISFIED:
            continue
        if name not in found or result.observed_at >= found[name].observed_at:
            found[name] = result
    return found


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
    settings: Settings,
    evidence: tuple[Evidence, ...],
    success_check: str,
    benefit: str,
    unlocks: frozenset[str] = frozenset({COMPARISON}),
) -> Proposal:
    costs = {
        "run_explainer": settings.run_cost,
        "rerun_explainer": settings.run_cost,
        "extend_comparison": settings.run_cost,
        "validate": settings.validate_cost,
        "paper_search": settings.search_cost,
    }
    return Proposal(
        objective_id=objective_id,
        target_outcome=outcome,
        proposed_by=by,
        evidence=evidence,
        success_check=success_check,
        expected_benefit=benefit,
        required_capability=capability,
        estimated_cost=costs[capability],
        unlocks=unlocks,
    )


@dataclass(frozen=True, slots=True)
class PlanComparison:
    settings: Settings
    name: str = "plan_comparison"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.USER_REQUEST})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        objective_id = event.objective_id
        if objective_id is None or objective_id not in snapshot.objectives:
            return []
        request = Evidence(
            source=event.provenance.source,
            claim=str(event.payload.get("text", "comparison requested")),
            observed_at=event.occurred_at,
        )
        return [
            _proposal(
                self.name,
                objective_id,
                run_outcome(name),
                capability="run_explainer",
                settings=self.settings,
                evidence=(request,),
                success_check=f"explainer {name} has results with its {self.settings.attribute}",
                benefit=f"explainer {name} is part of the requested comparison",
            )
            for name in self.settings.explainers_for(objective_id)
            if not _known(snapshot, objective_id, run_outcome(name))
        ]


@dataclass(frozen=True, slots=True)
class ComparisonProgress:
    settings: Settings
    name: str = "comparison_progress"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.OUTCOME})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        outcome = event.outcome
        goal = snapshot.goals.get(outcome.goal_id) if outcome else None
        if outcome is None or goal is None or outcome.status is not OutcomeStatus.SUCCEEDED:
            return []
        if explainer_of(goal) is None:
            return []  # only a finished run changes what can be checked
        found = results(snapshot, goal.objective_id, self.settings)
        requested = self.settings.explainers_for(goal.objective_id)
        pending = [n for n in requested if n not in found]
        evidence = tuple(found[n] for n in sorted(found))
        if pending and len(found) >= 2:
            return [
                _proposal(
                    self.name,
                    goal.objective_id,
                    VALIDATE,
                    capability="validate",
                    settings=self.settings,
                    evidence=evidence,
                    success_check="the finished results are consistent and complete",
                    benefit=f"catch problems while {', '.join(pending)} still runs",
                )
            ]
        if not pending:
            return [
                _proposal(
                    self.name,
                    goal.objective_id,
                    RECHECK,
                    capability="validate",
                    settings=self.settings,
                    evidence=evidence,
                    success_check="the comparison holds with every result",
                    benefit="the comparison uses every requested explainer",
                )
            ]
        return []


@dataclass(frozen=True, slots=True)
class ExplainerDiscovery:
    settings: Settings
    name: str = "explainer_discovery"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.OBSERVATION})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        objective_id = event.objective_id
        if objective_id is None or objective_id not in snapshot.objectives:
            return []
        found = next(
            (e for e in observed_findings(event) if isinstance(e.data.get("explainer"), str)),
            None,
        )
        if found is None:
            return []
        name = str(found.data["explainer"])
        if not name.strip():
            return []
        if name in self.settings.explainers_for(objective_id):
            if _known(snapshot, objective_id, run_outcome(name)):
                return []
            return [
                _proposal(
                    self.name,
                    objective_id,
                    run_outcome(name),
                    capability="run_explainer",
                    settings=self.settings,
                    evidence=(found,),
                    success_check=f"explainer {name} has results",
                    benefit=f"explainer {name} is part of the requested comparison",
                )
            ]
        return [
            _proposal(
                self.name,
                objective_id,
                extend_outcome(name),
                capability="extend_comparison",
                settings=self.settings,
                evidence=(found,),
                success_check=f"explainer {name} is in the comparison",
                benefit="a broader comparison, at the cost of budget the requested one needs",
                unlocks=frozenset(),  # not a deliverable the user asked for
            )
        ]


@dataclass(frozen=True, slots=True)
class CorrectiveRerun:
    """Proposes every rerun a finished check asked for that has not been done.

    It re-proposes on each finished outcome, not only the check's own: a rerun
    the budget cannot cover is excluded rather than adopted, so it has to be
    raised again for the stopping rule to see it as the remaining path when
    the objective is wound up.
    """

    settings: Settings
    name: str = "corrective_rerun"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.OUTCOME})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        outcome = event.outcome
        goal = snapshot.goals.get(outcome.goal_id) if outcome else None
        if outcome is None or goal is None or not outcome.is_final:
            return []
        requested: dict[str, Evidence] = {}
        for other in snapshot.goals_for(goal.objective_id):
            if other.state is not GoalState.SATISFIED:
                continue
            for found in other.evidence:
                name = found.data.get("rerun")
                split = found.data.get(self.settings.attribute)
                if isinstance(name, str) and isinstance(split, str):
                    requested.setdefault(rerun_outcome(name, split), found)
        return [
            _proposal(
                self.name,
                goal.objective_id,
                outcome_text,
                capability="rerun_explainer",
                settings=self.settings,
                evidence=(found,),
                success_check=f"the result has been redone: {outcome_text}",
                benefit="the redone result becomes comparable with the others",
            )
            for outcome_text, found in sorted(requested.items())
            if not _known(snapshot, goal.objective_id, outcome_text)
        ]
