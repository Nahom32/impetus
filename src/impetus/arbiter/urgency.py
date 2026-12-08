"""Urgency: does delaying this work threaten its objective's deadline?

A useful urgency estimate names a consequence. If validation takes 45 minutes
and the report is due in an hour, delaying it by more than 15 minutes
jeopardizes delivery; the estimate says exactly that, so the decision trace can
preserve the reasoning.

How long work takes is read from its cost estimate, in ``duration_resource``
(minutes by default), so durations live alongside other estimated costs.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import IntEnum

from impetus.core.budget import Usage
from impetus.core.protocols import RemainingWork
from impetus.core.records import Objective
from impetus.core.snapshot import Snapshot


class Threat(IntEnum):
    """Ordered so that a higher value ranks first."""

    NONE = 0
    """No deadline, or plenty of slack."""
    CRITICAL = 1
    """Cannot finish before the deadline even if started now."""
    THREATENED = 2
    """Can still finish in time, but only if started soon."""


@dataclass(frozen=True, slots=True)
class Urgency:
    threat: Threat
    slack: timedelta | None
    """Time left before the deadline after the work is done; None without a deadline."""
    consequence: str
    step: timedelta = timedelta(0)
    """How long the work itself is estimated to take, read from its cost."""
    left: timedelta | None = None
    """Time to the deadline; None without a deadline. With ``slack``, it gives the
    work judged against it: ``left - slack``."""


@dataclass(frozen=True, slots=True)
class UrgencyEstimator:
    margin: timedelta = timedelta(minutes=30)
    """Slack at or below which delay threatens the deadline."""
    duration_resource: str = "minutes"

    def estimate(
        self,
        objective: Objective,
        cost: Usage,
        now: datetime,
        *,
        remaining: timedelta | None = None,
    ) -> Urgency:
        """How urgent work costing ``cost`` is. With ``remaining``, the work the
        objective has left in all, slack is judged against whichever is longer."""
        step = timedelta(minutes=cost[self.duration_resource])
        if objective.deadline is None:
            return Urgency(Threat.NONE, None, "no deadline", step)
        left = objective.deadline - now
        duration = step
        if remaining is not None and remaining > duration:
            duration = remaining
        slack = left - duration
        if not duration:
            if left <= self.margin:
                return Urgency(Threat.THREATENED, slack, f"is due in {span(left)}", step, left)
            return Urgency(Threat.NONE, slack, f"{span(left)} to the deadline", step, left)
        takes = f"takes {span(duration)}"
        if slack < timedelta(0):
            return Urgency(
                Threat.CRITICAL,
                slack,
                f"{takes} but only {span(left)} remain before the deadline;"
                " it cannot finish in time",
                step,
                left,
            )
        if slack <= self.margin:
            return Urgency(
                Threat.THREATENED,
                slack,
                f"{takes} and the deadline is in {span(left)};"
                f" delaying it by more than {span(slack)} jeopardizes delivery",
                step,
                left,
            )
        return Urgency(Threat.NONE, slack, f"{takes}, {span(left)} to the deadline", step, left)


def span(delta: timedelta) -> str:
    """A duration in words: "45 min", "2 h 5 min", "3 days"."""
    minutes = max(round(delta.total_seconds() / 60), 0)
    days, minutes = divmod(minutes, 24 * 60)
    hours, minutes = divmod(minutes, 60)
    if days:
        return f"{days} day{'s' if days != 1 else ''}" + (f" {hours} h" if hours else "")
    if hours:
        return f"{hours} h" + (f" {minutes} min" if minutes else "")
    return f"{minutes} min"


def remaining_for(
    estimate: RemainingWork | None, objective: Objective, snapshot: Snapshot
) -> timedelta | None:
    """The objective's remaining work, if ``estimate`` is given and knows it."""
    if estimate is None:
        return None
    minutes = estimate.minutes(objective, snapshot)
    return None if minutes is None else timedelta(minutes=minutes)
