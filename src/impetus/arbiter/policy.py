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
from impetus.arbiter.selection import (
    ContextualSwitching,
    RuleStopping,
    Stop,
    Stopping,
    SwitchContext,
    Switching,
    progress,
)
from impetus.arbiter.switching import Switch, SwitchingPolicy
from impetus.arbiter.urgency import Threat, UrgencyEstimator, remaining_for
from impetus.core.ids import DecisionId, GoalId, ObjectiveId, new_decision_id, new_goal_id
from impetus.core.protocols import CapabilityRegistry, DeliveryCheck, RemainingWork
from impetus.core.records import (
    Alternative,
    Decision,
    DecisionAction,
    Event,
    Goal,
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
    ``ranker`` (e.g. an LLM or knowledge-graph scorer), ``urgency`` estimator,
    ``switching`` policy, or ``stopping`` rule, or implement ``core.Arbiter`` from
    scratch. The ranker, switching policy, and stopping rule together are the
    goal-selection policy (see ``selection``); admission, urgency, and the
    decision trace are the same whatever it is."""

    def __init__(
        self,
        *,
        ranker: Ranker | None = None,
        urgency: UrgencyEstimator | None = None,
        remaining: RemainingWork | None = None,
        switching: Switching | None = None,
        stopping: Stopping | None = None,
        delivery: DeliveryCheck | None = None,
        new_decision_id: Callable[[], DecisionId] = new_decision_id,
        new_goal_id: Callable[[], GoalId] = new_goal_id,
    ) -> None:
        self._ranker = ranker or RuleRanker()
        self._urgency = urgency or UrgencyEstimator()
        self._remaining = remaining
        self._switching = switching or SwitchingPolicy()
        self._stopping = stopping or RuleStopping()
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
        candidates, waiting = gather(
            snapshot, proposals, foreground=lambda goal: _foreground(capabilities, goal)
        )
        assessed = []
        for candidate in candidates:
            verdict = admit(candidate, snapshot, capabilities, now)
            urgency = self._urgency.estimate(
                candidate.objective,
                verdict.cost,
                now,
                remaining=remaining_for(self._remaining, candidate.objective, snapshot),
            )
            assessed.append(Assessed(verdict, urgency))
        ranked = self._ranker.rank([a for a in assessed if a.verdict.admitted])
        active = next((a for a in assessed if a.candidate.is_active), None)

        def external(a: Assessed) -> bool:
            work = a.candidate.goal or a.candidate.proposal
            assert work is not None
            capability = capabilities.get(work.required_capability)
            return capability is None or not capability.foreground

        choice = self._choose(trigger, snapshot, ranked, active, assessed, waiting, external)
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
        external: Callable[[Assessed], bool] = lambda a: False,
    ) -> _Choice:
        """What to do now. While the agent does foreground work, an external job
        (which does not need the agent) starts alongside it rather than
        challenging it: the switching rule decides only between foreground work."""
        ready = self._stopping.ready(trigger, snapshot, self._delivery, assessed, waiting)
        if ready is not None:
            return _stopped(ready)
        if not ranked:
            return _stopped(self._stopping.idle(trigger, snapshot, assessed, waiting))
        best = ranked[0]
        if active is None:
            return _Choice(DecisionAction.DISPATCH, f"start {_describe(best)}", best)
        working = not external(active)
        alongside = next((a for a in ranked if a is not active and external(a)), None)
        if working and alongside is not None and (best is alongside or best is active):
            return _alongside(alongside, active)
        if best is active:
            return _Choice(DecisionAction.CONTINUE, f"continue {_describe(best)}", active)
        if isinstance(self._switching, ContextualSwitching):
            ctx = SwitchContext(snapshot.taken_at, tuple(ranked), progress(active, snapshot))
            switch = self._switching.decide_in(active, best, ctx)
        else:
            switch = self._switching.decide(active, best)
        if switch.switch:
            return _Choice(DecisionAction.DISPATCH, switch.reason, best, switch=switch)
        if working and alongside is not None:
            return _alongside(alongside, active, kept=switch.reason)
        return _Choice(DecisionAction.CONTINUE, switch.reason, active, switch=switch)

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


def _foreground(capabilities: CapabilityRegistry, goal: Goal) -> bool:
    capability = capabilities.get(goal.required_capability)
    return capability is not None and capability.foreground


def _alongside(job: Assessed, active: Assessed, *, kept: str = "") -> _Choice:
    """Start an external job while the agent keeps its foreground work."""
    reason = (
        f"start {job.candidate.outcome!r} alongside {active.candidate.outcome!r}:"
        " it does not need the agent"
    )
    return _Choice(DecisionAction.DISPATCH, f"{kept}; {reason}" if kept else reason, job)


def _stopped(stop: Stop) -> _Choice:
    return _Choice(stop.action, stop.rationale, objective_id=stop.objective_id)
