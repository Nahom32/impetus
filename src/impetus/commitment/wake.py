"""Setting goals aside: what to save, and what should bring them back.

- Suspend: more valuable work interrupts the goal. Save a checkpoint, and
  resume when the interrupting goal changes state (finishes, blocks, or is
  set aside itself), or when one of the goal's own jobs finishes.
- Block: the goal can't progress until something external happens. Wake it on
  its running jobs, on unsatisfied dependencies, and at its objective's
  deadline, so it is reconsidered before time runs out.

Either way an idle goal's allowance goes back to the budget; a goal with a job
still running keeps it until the job's final usage is known.
"""

from collections.abc import Iterable
from datetime import datetime

from impetus.commitment.reservations import release_if_idle
from impetus.core.ids import GoalId
from impetus.core.lifecycle import GoalState
from impetus.core.records import (
    Checkpoint,
    Goal,
    Objective,
    WakeAt,
    WakeCondition,
    WakeOnGoal,
    WakeOnJob,
)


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
