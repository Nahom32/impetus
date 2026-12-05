"""Applies the arbiter's decisions as goal transitions, inside one unit of work.

Everything a decision changes (adopted goals, transitions, reservations, the
decision itself, and any dispatch request) is written through the same unit of
work, so it commits together or not at all.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime

from impetus.commitment.reservations import reserve
from impetus.commitment.session import Session, Transition
from impetus.commitment.stopping import (
    CompletionCheck,
    LatestAttemptSucceeded,
    close_open_goals,
    conclude,
    expire_overdue,
    latest_final,
)
from impetus.commitment.wake import block, resume_dependents, start_alongside, suspend
from impetus.commitment.wake import pause as pause_work
from impetus.core.ids import DedupKey, GoalId, attempt_id, new_goal_id
from impetus.core.lifecycle import OPEN_STATES, ClosureReason, GoalState
from impetus.core.protocols import UnitOfWork
from impetus.core.records import (
    ConclusionKind,
    Decision,
    DecisionAction,
    DispatchRequest,
    Event,
    EventKind,
    Goal,
    OutcomeStatus,
    Proposal,
)


@dataclass(frozen=True, slots=True)
class Commitment:
    """What applying one decision did."""

    decision: Decision
    adopted: tuple[GoalId, ...] = ()
    transitions: tuple[Transition, ...] = ()
    dispatch: DispatchRequest | None = None


class CommitmentManager:
    """Applies decisions, reviews the active goal, and handles cancellations.

    ``completion`` decides when a goal's evidence shows it is done (by default,
    when its latest attempt succeeded). A goal that has not passed after
    ``max_attempts`` attempts is closed as failed; attempts stopped because the
    work was paused do not count.

    ``foreground`` says whether a capability is foreground work: work the agent
    does itself, which keeps its goal Active while it runs and is paused, not
    left running, when another goal takes the foreground.
    """

    def __init__(
        self,
        *,
        completion: CompletionCheck | None = None,
        max_attempts: int = 3,
        new_goal_id: Callable[[], GoalId] = new_goal_id,
        foreground: Callable[[str], bool] = lambda capability: False,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self._completion = completion or LatestAttemptSucceeded()
        self._max_attempts = max_attempts
        self._new_goal_id = new_goal_id
        self._foreground = foreground

    # ------------------------------------------------------------------ review

    def review(self, uow: UnitOfWork, now: datetime) -> list[Transition]:
        """Bring goals up to date with what has happened, before the next decision.

        The active goal becomes Satisfied once its completion check passes, or
        Closed as failed once its attempts are used up without passing. A goal
        woken back to Ready when its job finished becomes Satisfied if that
        job's result passes. Objectives whose deadline has passed expire.
        """
        session = Session(uow)
        active = uow.snapshot().active_goal
        if active is not None:
            self._settle(session, active)
        for goal in uow.snapshot().goals.values():
            if goal.state is GoalState.READY and goal.attempts:
                self._settle(session, goal)
        expire_overdue(session, now)
        resume_dependents(session)
        return session.transitions

    def _settle(self, session: Session, goal: Goal) -> None:
        """Settle a goal whose latest attempt has finished: Satisfied if it passed,
        Closed as failed if it did not and its attempts are used up.

        This covers the active goal and a goal woken back to Ready by its job
        finishing, so a goal whose jobs run in the background is not retried past
        ``max_attempts``, nor mistaken for work still to do once it is done.
        """
        latest = latest_final(session, goal)
        if latest is None or latest.status is OutcomeStatus.CANCELLED:
            return  # unfinished, or stopped because the work was paused
        if self._completion.passed(goal, latest, session.uow.snapshot()):
            session.finish(goal, GoalState.SATISFIED)
        elif (tried := _counted_attempts(session, goal)) >= self._max_attempts:
            note = f"{tried} attempt(s) did not pass; the last {latest.status}"
            session.finish(goal, GoalState.CLOSED, reason=ClosureReason.FAILED, note=note)

    # ------------------------------------------------------------ cancellation

    def cancel(self, uow: UnitOfWork, event: Event) -> list[Transition]:
        """Close what a cancellation names: one goal, or a whole objective."""
        if event.kind is not EventKind.CANCELLATION:
            raise ValueError(f"{event.id} is a {event.kind} event, not a cancellation")
        session = Session(uow)
        snapshot = uow.snapshot()
        note = str(event.payload.get("reason", "cancelled"))
        if event.goal_id is not None:
            goal = snapshot.goals.get(event.goal_id)
            if goal is not None and goal.state in OPEN_STATES:
                session.finish(goal, GoalState.CLOSED, reason=ClosureReason.CANCELLED, note=note)
            return session.transitions
        objective = snapshot.objectives.get(event.objective_id) if event.objective_id else None
        if objective is not None and not objective.concluded:
            close_open_goals(session, objective.id, ClosureReason.CANCELLED, default_note=note)
            conclude(
                session, objective.id, ConclusionKind.CANCELLED, at=event.occurred_at, note=note
            )
        return session.transitions

    def apply(
        self, uow: UnitOfWork, decision: Decision, proposals: Sequence[Proposal] = ()
    ) -> Commitment:
        """Carry out ``decision``; ``proposals`` are those it was made from."""
        session = Session(uow)
        _fold_into_open_goals(session, proposals)
        adopted = self._adopt(session, decision, proposals)
        start: Goal | None = None
        match decision.action:
            case DecisionAction.DISPATCH:
                assert decision.goal_id is not None
                start = self._dispatch(session, decision, decision.goal_id)
            case DecisionAction.CONTINUE:
                assert decision.goal_id is not None
                start = self._continue(session, decision.goal_id)
            case DecisionAction.WAIT:
                _block_active_if_waiting_on_jobs(session, self._is_foreground)
            case DecisionAction.DELIVER:
                assert decision.objective_id is not None
                conclude(
                    session,
                    decision.objective_id,
                    ConclusionKind.DELIVERED,
                    at=decision.decided_at,
                    note=decision.rationale,
                )
                # what is still open is no longer needed: stop it, and settle what it used
                close_open_goals(
                    session,
                    decision.objective_id,
                    ClosureReason.CANCELLED,
                    default_note=f"not needed: {decision.objective_id} was delivered",
                )
            case DecisionAction.DELIVER_PARTIAL:
                assert decision.objective_id is not None
                _deliver_partially(session, decision, proposals)
        resume_dependents(session)
        uow.record_decision(decision)  # before the request, which cites it
        request = None if start is None else _request(session, decision, start)
        return Commitment(decision, tuple(adopted), tuple(session.transitions), request)

    # ---------------------------------------------------------------- adoption

    def _adopt(
        self, session: Session, decision: Decision, proposals: Sequence[Proposal]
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

    def _dispatch(self, session: Session, decision: Decision, goal_id: GoalId) -> Goal | None:
        """Make ``goal_id`` the active goal, setting the current one aside first.

        Returns the goal if a new attempt should start: always when it was just
        activated (an attempt interrupted by suspension is not resumed by the
        executor), and otherwise as for CONTINUE.
        """
        current = session.uow.snapshot().active_goal
        target = session.goal(goal_id)
        if (
            current is not None
            and current.id != goal_id
            and self._is_foreground(current)
            and _in_flight(session, current)
            and not self._is_foreground(target)
            and target.state in (GoalState.CANDIDATE, GoalState.READY)
        ):
            return self._start_alongside(session, target)
        if current is not None and current.id != goal_id:
            _set_aside(
                session,
                current,
                interrupted_by=goal_id,
                reason=decision.rationale,
                decision=decision,
                pause=self._is_foreground(current) and _in_flight(session, current),
            )
        target = session.goal(goal_id)
        if target.state is GoalState.CANDIDATE:
            target = session.save(target.transition(GoalState.READY))
        if target.state is GoalState.READY:
            objective, allowance = reserve(session.objective(target.objective_id), target)
            activated = target.transition(GoalState.ACTIVE, allowance=allowance)
            session.save_both(objective, activated)
            if self._completion.passed(
                activated, latest_final(session, activated), session.uow.snapshot()
            ):
                # e.g. woken after its job succeeded: already done, nothing to send
                session.finish(activated, GoalState.SATISFIED)
                return None
            return activated
        if target.state is not GoalState.ACTIVE:
            raise ValueError(f"cannot dispatch goal {goal_id}: it is {target.state}")
        return self._continue(session, goal_id)

    def _is_foreground(self, goal: Goal) -> bool:
        return self._foreground(goal.required_capability)

    def _start_alongside(self, session: Session, target: Goal) -> Goal:
        """Start an external job while foreground work keeps the agent: the goal
        goes from Ready straight to Blocked on its attempt, never taking the
        active slot, so the work in hand is not interrupted."""
        if target.state is GoalState.CANDIDATE:
            target = session.save(target.transition(GoalState.READY))
        objective, allowance = reserve(session.objective(target.objective_id), target)
        attempt = attempt_id(target.id, target.attempts + 1)
        blocked = start_alongside(objective, replace(target, allowance=allowance), attempt)
        return session.save_both(objective, blocked)

    def _continue(self, session: Session, goal_id: GoalId) -> Goal | None:
        """Keep the active goal; start another attempt once the last has finished."""
        goal = session.goal(goal_id)
        if goal.state is not GoalState.ACTIVE:
            raise ValueError(f"cannot continue goal {goal_id}: it is {goal.state}")
        if _in_flight(session, goal):
            return None
        objective, allowance = reserve(session.objective(goal.objective_id), goal)
        return session.save_both(objective, replace(goal, allowance=allowance))


def _deliver_partially(session: Session, decision: Decision, proposals: Sequence[Proposal]) -> None:
    """Close the objective's open goals and record what was left unresolved: the
    paths the budget could not cover, and the goals that failed."""
    assert decision.objective_id is not None
    outcomes = {p.dedup_key: p.target_outcome for p in proposals}
    snapshot = session.uow.snapshot()
    unresolved: dict[str, str] = {}
    for alternative in decision.alternatives:
        if alternative.eligible:
            continue
        goal = snapshot.goals.get(GoalId(alternative.subject))
        if goal is not None and goal.objective_id != decision.objective_id:
            continue
        outcome = goal.target_outcome if goal else outcomes.get(DedupKey(alternative.subject))
        unresolved[alternative.subject] = f"{outcome or alternative.subject}: {alternative.reason}"
    for goal in snapshot.goals_for(decision.objective_id):
        if goal.closure_reason is ClosureReason.FAILED:
            unresolved.setdefault(goal.id, f"{goal.target_outcome}: failed ({goal.closure_note})")
    close_open_goals(
        session,
        decision.objective_id,
        ClosureReason.PARTIAL_DELIVERY,
        notes=unresolved,
        default_note="objective delivered partially",
    )
    conclude(
        session,
        decision.objective_id,
        ConclusionKind.PARTIAL,
        at=decision.decided_at,
        note=decision.rationale,
        unresolved=tuple(unresolved.values()),
    )


def _counted_attempts(session: Session, goal: Goal) -> int:
    """Attempts that count against ``max_attempts``: all but those a pause stopped."""
    paused = 0
    for n in range(1, goal.attempts + 1):
        for event in session.uow.outcomes_for(attempt_id(goal.id, n)):
            outcome = event.outcome
            if outcome is not None and outcome.is_final:
                paused += outcome.status is OutcomeStatus.CANCELLED
                break
    return goal.attempts - paused


def _in_flight(session: Session, goal: Goal) -> bool:
    """Whether the goal's latest attempt has yet to report a final outcome."""
    if goal.attempts == 0:
        return False
    reports = session.uow.outcomes_for(attempt_id(goal.id, goal.attempts))
    return not any(e.outcome is not None and e.outcome.is_final for e in reports)


def _request(session: Session, decision: Decision, goal: Goal) -> DispatchRequest:
    """Start the goal's next attempt with a durable dispatch request.

    The request commits with the decision and transitions. The execution
    adapter sends it afterwards and marks it sent; a crash in between leaves it
    pending, to be replayed under the same attempt ID.
    """
    assert goal.allowance is not None
    started = session.save(replace(goal, attempts=goal.attempts + 1))
    request = DispatchRequest(
        attempt_id=attempt_id(started.id, started.attempts),
        goal_id=started.id,
        decision_id=decision.id,
        allowance=goal.allowance,
        requested_at=decision.decided_at,
    )
    session.uow.enqueue_dispatch(request)
    return request


def _set_aside(
    session: Session,
    goal: Goal,
    *,
    interrupted_by: GoalId,
    reason: str,
    decision: Decision,
    pause: bool = False,
) -> None:
    """Foreground work in progress is paused (its attempt stopped); a goal
    waiting on its own jobs is blocked on them; otherwise it is suspended."""
    objective = session.objective(goal.objective_id)
    if pause:
        objective, moved = pause_work(
            objective, goal, interrupted_by=interrupted_by, reason=reason, at=decision.decided_at
        )
        session.save_both(objective, moved)
        session.stop_unfinished(goal, f"paused: interrupted by {interrupted_by}")
        return
    if goal.outstanding_jobs:
        objective, moved = block(objective, goal)
    else:
        objective, moved = suspend(
            objective, goal, interrupted_by=interrupted_by, reason=reason, at=decision.decided_at
        )
    session.save_both(objective, moved)


def _block_active_if_waiting_on_jobs(session: Session, foreground: Callable[[Goal], bool]) -> None:
    """Free the foreground while the active goal waits on its external jobs.

    Foreground work is not waiting: the agent is doing it, so it stays Active.
    """
    current = session.uow.snapshot().active_goal
    if current is not None and current.outstanding_jobs and not foreground(current):
        objective, blocked = block(session.objective(current.objective_id), current)
        session.save_both(objective, blocked)


def _fold_into_open_goals(session: Session, proposals: Sequence[Proposal]) -> None:
    """Add new evidence and deliverables from proposals to the goals they match."""
    for proposal in proposals:
        goal = session.uow.snapshot().open_goal_for(proposal.dedup_key)
        if goal is None:
            continue
        new = tuple(e for e in proposal.evidence if e not in goal.evidence)
        unlocks = goal.unlocks | proposal.unlocks
        if new or unlocks != goal.unlocks:
            session.save(replace(goal, evidence=goal.evidence + new, unlocks=unlocks))
