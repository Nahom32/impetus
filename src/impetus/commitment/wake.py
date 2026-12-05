"""Setting goals aside: what to save, and what should bring them back.

- Suspend: more valuable work interrupts the goal. Save a checkpoint, and
  resume when the interrupting goal changes state (finishes, blocks, or is
  set aside itself), or when one of the goal's own jobs finishes.
- Pause: foreground work in progress is interrupted. Like suspending, but its
  running attempt is stopped, so the goal resumes only when the interrupting
  goal changes state, never because its own stopped attempt finished.
- Block: the goal can't progress until something external happens. Wake it on
  its running jobs, on unsatisfied dependencies, and at its objective's
  deadline, so it is reconsidered before time runs out.

Either way an idle goal's allowance goes back to the budget; a goal with a job
still running keeps it until the job's final usage is known.
"""

from collections.abc import Iterable
from datetime import datetime

from impetus.commitment.reservations import release_if_idle
from impetus.commitment.session import Session
from impetus.core.ids import AttemptId, GoalId
from impetus.core.lifecycle import TERMINAL_STATES, GoalState
from impetus.core.records import (
    Checkpoint,
    Goal,
    Objective,
    WakeAt,
    WakeCondition,
    WakeOnAttempt,
    WakeOnGoal,
    WakeOnJob,
)
from impetus.core.snapshot import Snapshot


def suspend(
    objective: Objective, goal: Goal, *, interrupted_by: GoalId, reason: str, at: datetime
) -> tuple[Objective, Goal]:
    """Move an Active goal to Suspended, with a checkpoint and resumption condition."""
    checkpoint = Checkpoint(
        summary=f"interrupted by {interrupted_by}: {reason}",
        saved_at=at,
        data={
            "interrupted_by": interrupted_by,
            "attempts": goal.attempts,
            "evidence_seen": len(goal.evidence),
        },
    )
    wake: tuple[WakeCondition, ...] = (WakeOnGoal(interrupted_by), *_job_wakes(goal))
    suspended = goal.transition(GoalState.SUSPENDED, checkpoint=checkpoint, wake_conditions=wake)
    return release_if_idle(objective, suspended)


def pause(
    objective: Objective, goal: Goal, *, interrupted_by: GoalId, reason: str, at: datetime
) -> tuple[Objective, Goal]:
    """Move Active foreground work to Suspended while its attempt is stopped.

    The checkpoint names the stopped attempt. The goal wakes only on the goal
    that interrupted it: its own attempt finishing is the stop, not progress.
    """
    checkpoint = Checkpoint(
        summary=f"paused, interrupted by {interrupted_by}: {reason}",
        saved_at=at,
        data={
            "interrupted_by": interrupted_by,
            "attempts": goal.attempts,
            "paused_attempt": goal.attempts,
            "evidence_seen": len(goal.evidence),
        },
    )
    paused = goal.transition(
        GoalState.SUSPENDED, checkpoint=checkpoint, wake_conditions=(WakeOnGoal(interrupted_by),)
    )
    return release_if_idle(objective, paused)


def start_alongside(objective: Objective, goal: Goal, attempt: AttemptId) -> Goal:
    """Move a Ready goal, its allowance reserved, straight to Blocked on the
    attempt about to start: an external job that runs alongside foreground
    work, so it never takes the active slot. Its allowance stays reserved."""
    wake: list[WakeCondition] = [WakeOnAttempt(attempt)]
    if objective.deadline is not None:
        wake.append(WakeAt(objective.deadline))
    return goal.transition(GoalState.BLOCKED, wake_conditions=tuple(wake))


def block(
    objective: Objective, goal: Goal, *, pending: Iterable[GoalId] = ()
) -> tuple[Objective, Goal]:
    """Move an Active goal to Blocked until a job, dependency, or deadline wakes it.

    ``pending`` lists the goal's dependencies that are not yet satisfied.
    Raises ``ValueError`` if nothing could ever wake the goal.
    """
    wake: list[WakeCondition] = [*_job_wakes(goal), *(WakeOnGoal(d) for d in sorted(pending))]
    if objective.deadline is not None:
        wake.append(WakeAt(objective.deadline))
    if not wake:
        raise ValueError(
            f"goal {goal.id} has no running job, pending dependency, or deadline to wake it"
        )
    blocked = goal.transition(GoalState.BLOCKED, wake_conditions=tuple(wake))
    return release_if_idle(objective, blocked)


def _job_wakes(goal: Goal) -> Iterable[WakeOnJob]:
    return (WakeOnJob(job) for job in sorted(goal.outstanding_jobs))


def resume_dependents(session: Session) -> None:
    """Wake goals waiting on a goal that has finished, or that this session moved
    out of the foreground (it became Blocked or Suspended, say).

    The event adapter wakes goals when an event changes things; this does the
    same for changes the commitment manager makes itself, such as an
    interrupting goal becoming Satisfied, so the goal it suspended resumes now
    rather than at the next event. Repeats until nothing more wakes.
    """
    while True:
        snapshot = session.uow.snapshot()
        moved = {t.goal_id for t in session.transitions}
        ready = [
            goal
            for goal in snapshot.goals_in(GoalState.SUSPENDED, GoalState.BLOCKED)
            if any(
                isinstance(c, WakeOnGoal) and _released(snapshot, c.goal_id, moved)
                for c in goal.wake_conditions
            )
        ]
        if not ready:
            return
        for goal in sorted(ready, key=lambda g: g.id):
            session.save(goal.transition(GoalState.READY, wake_conditions=()))


def _released(snapshot: Snapshot, goal_id: GoalId, moved: set[GoalId]) -> bool:
    """Whether the awaited goal no longer holds things up.

    It becoming Active (as when it is the goal that interrupted the waiter) is
    not a reason to wake.
    """
    awaited = snapshot.goals.get(goal_id)
    if awaited is None or awaited.state is GoalState.ACTIVE:
        return False
    return awaited.state in TERMINAL_STATES or goal_id in moved
