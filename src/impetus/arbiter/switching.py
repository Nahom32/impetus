"""Switching hysteresis: keep the active goal unless switching is clearly worth it.

Interrupting work has a cost: context is lost, a checkpoint must be saved, and
running jobs may be wasted. So the best-ranked challenger replaces the active
goal only if its advantage outweighs that cost. Advantage is measured by the
ranking tier that separates them:

- a higher objective priority or a more urgent deadline always justifies a
  switch (by default);
- unlocking more deliverables justifies one only by at least ``unlock_margin``;
- being cheaper never does.

When the active goal has jobs running, interrupting it wastes more, so only the
tiers up to ``with_running_jobs`` (time pressure, by default) can justify it.
"""

from dataclasses import dataclass

from impetus.arbiter.ranking import Assessed, Tier, compare, deciding_tier, rank_of


@dataclass(frozen=True, slots=True)
class Switch:
    switch: bool
    reason: str


@dataclass(frozen=True, slots=True)
class SwitchingPolicy:
    interruptible_by: Tier = Tier.UNLOCKS
    """The least important tier at which a challenger may interrupt."""
    with_running_jobs: Tier = Tier.THREAT
    """The same, when the active goal has outstanding jobs."""
    unlock_margin: int = 2
    """Extra deliverables a challenger must unlock to interrupt on that tier alone."""

    def __post_init__(self) -> None:
        if self.unlock_margin < 1:
            raise ValueError("unlock_margin must be at least 1")

    def decide(self, active: Assessed, challenger: Assessed) -> Switch:
        """Should ``challenger``, which outranks ``active``, replace it?"""
        a, c = rank_of(active), rank_of(challenger)
        tier = deciding_tier(c, a)
        name, other = active.candidate.outcome, challenger.candidate.outcome
        goal = active.candidate.goal
        running = goal is not None and bool(goal.outstanding_jobs)
        limit = self.with_running_jobs if running else self.interruptible_by
        why = compare(challenger, active)

        if tier > limit:
            context = " while its jobs are running" if running else ""
            return Switch(
                False,
                f"keeping {name!r}: {other!r} leads only on {tier.name.lower()}"
                f" ({why}), not enough to interrupt it{context}",
            )
        if tier is Tier.UNLOCKS and c.unlocks - a.unlocks < self.unlock_margin:
            return Switch(
                False,
                f"keeping {name!r}: {other!r} unlocks {c.unlocks - a.unlocks} more"
                f" deliverable(s), below the interruption cost of {self.unlock_margin}",
            )
        return Switch(True, f"switching from {name!r} to {other!r} ({why})")
