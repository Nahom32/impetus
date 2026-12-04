"""The rule-based arbiter: admission, urgency, ranking, and hysteresis composed.

On each trigger the arbiter considers every runnable goal and every new
proposal, admits those that may run, ranks them, and then:

- keeps the active goal (CONTINUE) unless a challenger's advantage outweighs
  interrupting it, in which case it starts the challenger (DISPATCH);
- with nothing active, starts the best-ranked work (DISPATCH);
- with nothing admissible, applies the stopping rule: WAIT while a job or wake
  condition can still enable progress; DELIVER_PARTIAL when every remaining path
  exceeds the budget, or when a goal failed and nothing else can run; DELIVER
  when all of the objective's goals are done.

With a ``delivery`` check, an objective whose own checks pass is delivered
before anything else is considered for it, so optional extras never hold up
the result. Work the objective cannot run at all (a capability it does not
permit) is never a remaining path: it is reported as excluded but does not
stop the objective from being delivered.

Choosing a proposal that has no goal yet names a fresh goal ID in the decision;
the commitment manager adopts the proposal under that ID. The selected
alternative's subject is the proposal's dedup key, so the manager can find it.

Every candidate becomes an ``Alternative`` with the reason it was chosen,
ranked lower, or excluded, and, when its objective has a deadline, the
consequence of delaying it; together with the budgets this is the decision trace.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from impetus.arbiter.admission import admit
from impetus.arbiter.candidates import Waiting, gather
from impetus.arbiter.ranking import Assessed, Ranker, RuleRanker
from impetus.arbiter.switching import Switch, SwitchingPolicy
from impetus.arbiter.urgency import Threat, UrgencyEstimator
from impetus.core.ids import DecisionId, GoalId, ObjectiveId, new_decision_id, new_goal_id
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.protocols import CapabilityRegistry, DeliveryCheck
from impetus.core.records import (
    Alternative,
    Decision,
    DecisionAction,
    Event,
    Proposal,
)
from impetus.core.snapshot import Snapshot


@dataclass(frozen=True, slots=True)
class _Choice:
    action: DecisionAction
    rationale: str
    selected: Assessed | None = None
    objective_id: ObjectiveId | None = None
    switch: Switch | None = None


class RuleArbiter:
    """Explicit, explainable rules. Each part is replaceable: pass a different
    ``ranker`` (e.g. an LLM or knowledge-graph scorer), ``urgency`` estimator, or
    ``switching`` policy, or implement ``core.Arbiter`` from scratch."""

    def __init__(
        self,
        *,
        ranker: Ranker | None = None,
        urgency: UrgencyEstimator | None = None,
        switching: SwitchingPolicy | None = None,
        delivery: DeliveryCheck | None = None,
        new_decision_id: Callable[[], DecisionId] = new_decision_id,
        new_goal_id: Callable[[], GoalId] = new_goal_id,
    ) -> None:
        self._ranker = ranker or RuleRanker()
        self._urgency = urgency or UrgencyEstimator()
        self._switching = switching or SwitchingPolicy()
        self._delivery = delivery
        self._new_decision_id = new_decision_id
        self._new_goal_id = new_goal_id

    def decide(
        self,
        trigger: Event,
        snapshot: Snapshot,
        proposals: Sequence[Proposal],
        capabilities: CapabilityRegistry,
    ) -> Decision:
        now = snapshot.taken_at
        candidates, waiting = gather(snapshot, proposals)
        assessed = []
        for candidate in candidates:
            verdict = admit(candidate, snapshot, capabilities, now)
            urgency = self._urgency.estimate(candidate.objective, verdict.cost, now)
            assessed.append(Assessed(verdict, urgency))
        ranked = self._ranker.rank([a for a in assessed if a.verdict.admitted])
        active = next((a for a in assessed if a.candidate.is_active), None)

        choice = self._choose(trigger, snapshot, ranked, active, assessed, waiting)
        goal_id: GoalId | None = None
        if choice.selected is not None:
            goal = choice.selected.candidate.goal
            goal_id = goal.id if goal is not None else self._new_goal_id()
        return Decision(
            id=self._new_decision_id(),
            trigger=trigger.id,
            action=choice.action,
            rationale=choice.rationale,
            decided_at=now,
            budgets={o.id: o.budget for o in snapshot.objectives.values()},
            goal_id=goal_id,
            objective_id=choice.objective_id
            or (choice.selected.candidate.objective.id if choice.selected else None),
            alternatives=self._alternatives(assessed, ranked, waiting, choice),
        )

    # ------------------------------------------------------------- choosing

    def _choose(
        self,
        trigger: Event,
        snapshot: Snapshot,
        ranked: list[Assessed],
        active: Assessed | None,
        assessed: list[Assessed],
        waiting: list[Waiting],
    ) -> _Choice:
        if (deliverable := self._deliverable(trigger, snapshot)) is not None:
            return deliverable
        if not ranked:
            return self._stop(trigger, snapshot, assessed, waiting)
        best = ranked[0]
        if active is None:
            return _Choice(DecisionAction.DISPATCH, f"start {_describe(best)}", best)
        if best is active:
            return _Choice(DecisionAction.CONTINUE, f"continue {_describe(best)}", active)
        switch = self._switching.decide(active, best)
        if switch.switch:
            return _Choice(DecisionAction.DISPATCH, switch.reason, best, switch=switch)
        return _Choice(DecisionAction.CONTINUE, switch.reason, active, switch=switch)

    def _deliverable(self, trigger: Event, snapshot: Snapshot) -> _Choice | None:
        """Deliver an objective whose own checks pass, the trigger's first."""
        if self._delivery is None:
            return None
        focus = _objective_of(trigger, snapshot)
        for objective in sorted(
            snapshot.objectives.values(), key=lambda o: (o.id != focus, -o.priority, o.id)
        ):
            if objective.concluded:
                continue
            reason = self._delivery.ready(objective, snapshot)
            if reason:
                return _Choice(
                    DecisionAction.DELIVER,
                    f"{objective.id} is ready to deliver: {reason}",
                    objective_id=objective.id,
                )
        return None

    def _stop(
        self,
        trigger: Event,
        snapshot: Snapshot,
        assessed: list[Assessed],
        waiting: list[Waiting],
    ) -> _Choice:
        """Nothing can run now: wait, deliver what is useful, or deliver."""
        focus = _objective_of(trigger, snapshot)
        objectives = (
            [snapshot.objective(focus)]
            if focus is not None
            else sorted(snapshot.objectives.values(), key=lambda o: (-o.priority, o.id))
        )
        for objective in objectives:
            if objective.concluded:
                continue
            goals = snapshot.goals_for(objective.id)
            pending = [w for w in waiting if w.goal.objective_id == objective.id]
            running = [g for g in goals if g.outstanding_jobs]
            if pending or running:
                names = sorted({g.id for g in running} | {w.goal.id for w in pending})
                return _Choice(
                    DecisionAction.WAIT,
                    f"nothing can run now; waiting on {', '.join(names)} to make progress",
                    objective_id=objective.id,
                )
            excluded = [
                a
                for a in assessed
                if a.candidate.objective.id == objective.id and not a.verdict.out_of_scope
            ]
            if excluded and all(_over_budget(a) for a in excluded):
                outcomes = ", ".join(repr(a.candidate.outcome) for a in excluded)
                return _Choice(
                    DecisionAction.DELIVER_PARTIAL,
                    f"every remaining path exceeds the budget ({outcomes});"
                    " delivering the useful partial result",
                    objective_id=objective.id,
                )
            done = any(g.state is GoalState.SATISFIED for g in goals)
            failed = [g for g in goals if g.closure_reason is ClosureReason.FAILED]
            if done and not excluded and failed:
                outcomes = ", ".join(repr(g.target_outcome) for g in failed)
                return _Choice(
                    DecisionAction.DELIVER_PARTIAL,
                    f"{outcomes} failed and nothing else can run;"
                    " delivering what was done, with what failed",
                    objective_id=objective.id,
                )
            if done and not excluded:
                return _Choice(
                    DecisionAction.DELIVER,
                    f"every goal of {objective.id} is finished; delivering",
                    objective_id=objective.id,
                )
        return _Choice(DecisionAction.WAIT, "nothing is runnable", objective_id=focus)

    # --------------------------------------------------------- alternatives

    def _alternatives(
        self,
        assessed: list[Assessed],
        ranked: list[Assessed],
        waiting: list[Waiting],
        choice: _Choice,
    ) -> tuple[Alternative, ...]:
        selected = choice.selected
        leader = selected or (ranked[0] if ranked else None)
        alternatives = []
        for a in sorted(assessed, key=lambda a: str(a.candidate.subject)):
            subject = a.candidate.subject
            urgency = "" if a.urgency.slack is None else a.urgency.consequence
            if a is selected:
                alternatives.append(
                    Alternative(
                        subject=subject, selected=True, reason=choice.rationale, urgency=urgency
                    )
                )
            elif not a.verdict.admitted:
                reason = "; ".join(a.verdict.reasons)
                alternatives.append(
                    Alternative(
                        subject=subject,
                        selected=False,
                        reason=reason,
                        eligible=False,
                        urgency=urgency,
                    )
                )
            elif choice.action is DecisionAction.DELIVER:
                delivered = choice.objective_id
                reason = (
                    f"not needed: {delivered} is delivered without it"
                    if a.candidate.objective.id == delivered
                    else f"deferred while {delivered} is delivered"
                )
                alternatives.append(Alternative(subject=subject, selected=False, reason=reason))
            else:
                if choice.switch is not None and not choice.switch.switch and a is ranked[0]:
                    reason = choice.switch.reason
                else:
                    assert leader is not None
                    reason = f"ranked lower: {self._ranker.explain(leader, a)}"
                alternatives.append(
                    Alternative(subject=subject, selected=False, reason=reason, urgency=urgency)
                )
        alternatives.extend(
            Alternative(subject=w.goal.id, selected=False, reason=w.reason, eligible=False)
            for w in waiting
        )
        return tuple(alternatives)


def _describe(chosen: Assessed) -> str:
    """The chosen work and its most pressing reason."""
    text = repr(chosen.candidate.outcome)
    if chosen.urgency.threat is not Threat.NONE:
        return f"{text}: it {chosen.urgency.consequence}"
    return f"{text}: the highest-ranked admitted work"


def _over_budget(assessed: Assessed) -> bool:
    reasons = assessed.verdict.reasons
    return bool(reasons) and all(r.startswith("over budget") for r in reasons)


def _objective_of(trigger: Event, snapshot: Snapshot) -> ObjectiveId | None:
    if trigger.goal_id is not None and trigger.goal_id in snapshot.goals:
        return snapshot.goal(trigger.goal_id).objective_id
    if trigger.objective_id is not None and trigger.objective_id in snapshot.objectives:
        return trigger.objective_id
    return None
