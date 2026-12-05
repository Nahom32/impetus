"""Which wake conditions an event satisfies."""

from collections.abc import Mapping

from impetus.core.ids import GoalId
from impetus.core.lifecycle import TERMINAL_STATES, GoalState
from impetus.core.records import (
    Event,
    Goal,
    WakeAt,
    WakeCondition,
    WakeOnAttempt,
    WakeOnEvent,
    WakeOnGoal,
    WakeOnJob,
)

WAKEABLE_STATES = frozenset({GoalState.BLOCKED, GoalState.SUSPENDED})


def is_met(
    condition: WakeCondition,
    goal: Goal,
    event: Event,
    *,
    before: Mapping[GoalId, Goal],
    after: Mapping[GoalId, Goal],
) -> bool:
    """Whether ``event`` (with the goal changes it caused) satisfies ``condition``.

    ``before`` and ``after`` are the goals as they were when the event arrived
    and as they are now.

    - ``WakeOnJob``: the job reported a final outcome.
    - ``WakeOnAttempt``: the attempt reported a final outcome.
    - ``WakeAt``: the event arrived at or after the wake time.
    - ``WakeOnEvent``: an event of that kind arrived that concerns the goal —
      it names the goal, names the goal's objective, or names neither.
    - ``WakeOnGoal``: the dependency changed state, or has already finished.
    """
    match condition:
        case WakeOnJob(job_id):
            outcome = event.outcome
            return outcome is not None and outcome.is_final and outcome.job_id == job_id
        case WakeOnAttempt(attempt):
            outcome = event.outcome
            return outcome is not None and outcome.is_final and outcome.attempt_id == attempt
        case WakeAt(at):
            return event.provenance.received_at >= at
        case WakeOnEvent(kind):
            return event.kind is kind and _concerns(event, goal)
        case WakeOnGoal(dependency):
            now = after.get(dependency)
            if now is None:
                return False
            then = before.get(dependency)
            return now.state in TERMINAL_STATES or (then is not None and then.state != now.state)


def _concerns(event: Event, goal: Goal) -> bool:
    if event.goal_id is not None:
        return event.goal_id == goal.id
    if event.objective_id is not None:
        return event.objective_id == goal.objective_id
    return True


def wake(goal: Goal) -> Goal:
    """Move a blocked or suspended goal back to Ready, keeping its checkpoint."""
    return goal.transition(GoalState.READY, wake_conditions=())
