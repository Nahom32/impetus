"""Switching hysteresis: keep the active goal unless switching is clearly worth it.

Interrupting work has a cost: context is lost, a checkpoint must be saved, and
running jobs may be wasted. So the best-ranked challenger replaces the active
goal only if its advantage outweighs that cost. Advantage is measured by the
ranking tier that separates them:

- a higher objective priority or a more urgent deadline (less slack) always
  justifies a switch (by default);
- unlocking more deliverables justifies one only by at least ``unlock_margin``;
- being cheaper never does.

With ``slack_alone_interrupts=False`` (strict switching), leading on the
deadline tier justifies a switch only if the challenger's own deadline is
threatened. Tested on three held-out workflows, strict switching avoided
unwarranted switches but missed deadlines, with lookahead and without it
(``docs/lookahead-third-workflow.md``), so it is an option, not the default.

An active goal waiting on its own running jobs isn't a candidate at all (see
``candidates.gather``): it gets blocked on them, freeing the foreground.
"""

from dataclasses import dataclass

from impetus.arbiter.ranking import Assessed, Tier, compare, deciding_tier, rank_of
from impetus.arbiter.urgency import Threat


@dataclass(frozen=True, slots=True)
class Switch:
    switch: bool
    reason: str


@dataclass(frozen=True, slots=True)
class SwitchingPolicy:
    interruptible_by: Tier = Tier.UNLOCKS
    """The least important tier at which a challenger may interrupt."""
    unlock_margin: int = 2
    """Extra deliverables a challenger must unlock to interrupt on that tier alone."""
    slack_alone_interrupts: bool = True
    """Whether less slack alone, with no deadline threatened, may interrupt."""

    def __post_init__(self) -> None:
        if self.unlock_margin < 1:
            raise ValueError("unlock_margin must be at least 1")

    def decide(self, active: Assessed, challenger: Assessed) -> Switch:
        """Should ``challenger``, which outranks ``active``, replace it?"""
        a, c = rank_of(active), rank_of(challenger)
        tier = deciding_tier(c, a)
        name, other = active.candidate.outcome, challenger.candidate.outcome
        why = compare(challenger, active)

        if tier > self.interruptible_by:
            return Switch(
                False,
                f"keeping {name!r}: {other!r} leads only on {tier.name.lower()}"
                f" ({why}), not enough to interrupt it",
            )
        if (
            tier is Tier.THREAT
            and not self.slack_alone_interrupts
            and challenger.urgency.threat is Threat.NONE
        ):
            return Switch(
                False,
                f"keeping {name!r}: {other!r} has less slack ({why}),"
                " but its deadline is not threatened",
            )
        if tier is Tier.UNLOCKS and c.unlocks - a.unlocks < self.unlock_margin:
            return Switch(
                False,
                f"keeping {name!r}: {other!r} unlocks {c.unlocks - a.unlocks} more"
                f" deliverable(s), below the interruption cost of {self.unlock_margin}",
            )
        return Switch(True, f"switching from {name!r} to {other!r} ({why})")
