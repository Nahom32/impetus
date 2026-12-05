"""Timers the runtime fires: deadlines and timed wake-ups.

Each open objective with a deadline gets a ``deadline_near`` timer ``warning``
before it, so the arbiter reconsiders while there is still time to act, and a
``deadline`` timer when it passes, so the commitment manager expires it. Given
an estimate of each objective's remaining work, it also gets a ``threatened``
timer when that work would leave only ``warning`` before the deadline, so the
arbiter reconsiders as the objective becomes threatened. A
waiting goal with a ``WakeAt`` condition gets a ``wake`` timer at that time.
Timer events are keyed by name and time, so each fires once however often the
schedule is checked.
"""

from datetime import datetime, timedelta

from impetus.core.protocols import RemainingWork
from impetus.core.records import WakeAt
from impetus.core.snapshot import Snapshot
from impetus.events.sources.timer import Timer
from impetus.events.wake import WAKEABLE_STATES


def scheduled(
    snapshot: Snapshot, warning: timedelta, remaining: RemainingWork | None = None
) -> list[Timer]:
    """Every timer the current state calls for, due or not, by time."""
    timers: list[Timer] = []
    for objective in snapshot.objectives.values():
        if objective.concluded or objective.deadline is None:
            continue
        left = remaining.minutes(objective, snapshot) if remaining is not None else None
        if left:
            timers.append(
                Timer(
                    name="threatened",
                    fire_at=objective.deadline - warning - timedelta(minutes=left),
                    objective_id=objective.id,
                )
            )
        timers.append(
            Timer(
                name="deadline_near",
                fire_at=objective.deadline - warning,
                objective_id=objective.id,
            )
        )
        timers.append(Timer(name="deadline", fire_at=objective.deadline, objective_id=objective.id))
    for goal in snapshot.goals.values():
        if goal.state not in WAKEABLE_STATES:
            continue
        for condition in goal.wake_conditions:
            if isinstance(condition, WakeAt):
                timers.append(Timer(name="wake", fire_at=condition.at, goal_id=goal.id))
    return sorted(timers, key=lambda t: (t.fire_at, t.name, str(t.objective_id or t.goal_id)))


def due(
    snapshot: Snapshot, now: datetime, warning: timedelta, remaining: RemainingWork | None = None
) -> list[Timer]:
    return [t for t in scheduled(snapshot, warning, remaining) if t.fire_at <= now]


def next_due(
    snapshot: Snapshot, now: datetime, warning: timedelta, remaining: RemainingWork | None = None
) -> datetime | None:
    """When the next timer that has not fired yet is due."""
    upcoming = (t.fire_at for t in scheduled(snapshot, warning, remaining) if t.fire_at > now)
    return next(iter(sorted(upcoming)), None)
