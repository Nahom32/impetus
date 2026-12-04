"""Applies the arbiter's decisions as goal transitions, inside one unit of work.

Everything a decision changes (adopted goals, transitions, reservations, the
decision itself, and any dispatch request) is written through the same unit of
work, so it commits together or not at all.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace

from impetus.commitment.reservations import reserve
from impetus.commitment.wake import block, suspend
from impetus.core.ids import DedupKey, GoalId, ObjectiveId, new_goal_id
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import UnitOfWork
from impetus.core.records import (
    Decision,
    DecisionAction,
    DispatchRequest,
    Goal,
    Objective,
    Proposal,
)


@dataclass(frozen=True, slots=True)
class Transition:
    goal_id: GoalId
    source: GoalState | None
    """None for a newly adopted goal."""
    target: GoalState


@dataclass(frozen=True, slots=True)
class Commitment:
    """What applying one decision did."""

    decision: Decision
    adopted: tuple[GoalId, ...] = ()
    transitions: tuple[Transition, ...] = ()
    dispatch: DispatchRequest | None = None


@dataclass
class _Session:
    """Reads the unit of work's current state and records every change made."""

    uow: UnitOfWork
    transitions: list[Transition] = field(default_factory=list)

    def goal(self, goal_id: GoalId) -> Goal:
        return self.uow.snapshot().goal(goal_id)

    def objective(self, objective_id: ObjectiveId) -> Objective:
        return self.uow.snapshot().objective(objective_id)

    def save(self, goal: Goal) -> Goal:
        previous = self.uow.snapshot().goals.get(goal.id)
        self.uow.save_goal(goal)
        if previous is None or previous.state is not goal.state:
            source = None if previous is None else previous.state
            self.transitions.append(Transition(goal.id, source, goal.state))
        return goal

    def save_both(self, objective: Objective, goal: Goal) -> Goal:
        self.uow.save_objective(objective)
        return self.save(goal)


class CommitmentManager:
    def __init__(self, *, new_goal_id: Callable[[], GoalId] = new_goal_id) -> None:
        self._new_goal_id = new_goal_id

    def apply(
        self, uow: UnitOfWork, decision: Decision, proposals: Sequence[Proposal] = ()
    ) -> Commitment:
        """Carry out ``decision``; ``proposals`` are those it was made from."""
        session = _Session(uow)
        _fold_into_open_goals(session, proposals)
        adopted = self._adopt(session, decision, proposals)
        match decision.action:
            case DecisionAction.DISPATCH:
                assert decision.goal_id is not None
                self._dispatch(session, decision, decision.goal_id)
            case DecisionAction.WAIT:
                _block_active_if_waiting_on_jobs(session)
            case _:
                pass
        uow.record_decision(decision)
        return Commitment(decision, tuple(adopted), tuple(session.transitions))

    # ---------------------------------------------------------------- adoption

    def _adopt(
        self, session: _Session, decision: Decision, proposals: Sequence[Proposal]
    ) -> list[GoalId]:
        """Adopt every admitted proposal: the selected one under the decision's
        goal ID, the others under fresh IDs. Excluded proposals are not adopted."""
        by_key: dict[DedupKey, Proposal] = {}
        for p in proposals:
            by_key.setdefault(p.dedup_key, p)
        adopted = []
        for alternative in decision.alternatives:
            proposal = by_key.get(DedupKey(alternative.subject))
            if proposal is None or not alternative.eligible:
                continue
            if alternative.selected:
                assert decision.goal_id is not None
                goal_id = decision.goal_id
            else:
                goal_id = self._new_goal_id()
            candidate = session.save(Goal.from_proposal(goal_id, proposal))
            session.save(candidate.transition(GoalState.READY))
            adopted.append(goal_id)
        return adopted

    # ---------------------------------------------------------------- dispatch

    def _dispatch(self, session: _Session, decision: Decision, goal_id: GoalId) -> Goal:
        """Make ``goal_id`` the active goal, setting the current one aside first."""
        current = session.uow.snapshot().active_goal
        if current is not None and current.id != goal_id:
            _set_aside(
                session,
                current,
                interrupted_by=goal_id,
                reason=decision.rationale,
                decision=decision,
            )
        target = session.goal(goal_id)
        if target.state is GoalState.CANDIDATE:
            target = session.save(target.transition(GoalState.READY))
        if target.state is GoalState.READY:
            objective, allowance = reserve(session.objective(target.objective_id), target)
            target = session.save_both(
                objective, target.transition(GoalState.ACTIVE, allowance=allowance)
            )
        if target.state is not GoalState.ACTIVE:
            raise ValueError(f"cannot dispatch goal {goal_id}: it is {target.state}")
        return target


def _set_aside(
    session: _Session, goal: Goal, *, interrupted_by: GoalId, reason: str, decision: Decision
) -> None:
    """A goal waiting on its own jobs is blocked on them; otherwise it is suspended."""
    objective = session.objective(goal.objective_id)
    if goal.outstanding_jobs:
        objective, moved = block(objective, goal)
    else:
        objective, moved = suspend(
            objective, goal, interrupted_by=interrupted_by, reason=reason, at=decision.decided_at
        )
    session.save_both(objective, moved)


def _block_active_if_waiting_on_jobs(session: _Session) -> None:
    """Free the foreground while the active goal waits on its jobs."""
    current = session.uow.snapshot().active_goal
    if current is not None and current.outstanding_jobs:
        objective, blocked = block(session.objective(current.objective_id), current)
        session.save_both(objective, blocked)


def _fold_into_open_goals(session: _Session, proposals: Sequence[Proposal]) -> None:
    """Add new evidence and deliverables from proposals to the goals they match."""
    for proposal in proposals:
        goal = session.uow.snapshot().open_goal_for(proposal.dedup_key)
        if goal is None:
            continue
        new = tuple(e for e in proposal.evidence if e not in goal.evidence)
        unlocks = goal.unlocks | proposal.unlocks
        if new or unlocks != goal.unlocks:
            session.save(replace(goal, evidence=goal.evidence + new, unlocks=unlocks))
