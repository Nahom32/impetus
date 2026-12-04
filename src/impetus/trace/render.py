"""Renders decisions as text a person can follow.

A rendered decision says what was decided and why, lists every alternative
with the reason it was chosen, ranked lower, or excluded, and, where a deadline
applied, what delaying it would cost. It ends with each objective's budget as
it stood when the decision was made. Given the snapshot the decision was made
from, goals are shown with the outcome they pursue as well as their ID.
"""

from datetime import UTC, datetime

from impetus.core.budget import Budget
from impetus.core.ids import GoalId
from impetus.core.records import Alternative, Decision
from impetus.core.snapshot import Snapshot

_LABELS = {"chosen": "chosen", "lower": "ranked lower", "excluded": "not eligible"}
_WIDTH = max(len(label) for label in _LABELS.values()) + 2


def when(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def amount(value: float) -> str:
    return f"{value:g}"


def render_budget(budget: Budget) -> list[str]:
    """One line per resource: spent, reserved, limit, and what is left."""
    resources = sorted(budget.limit.resources | budget.spent.resources | budget.reserved.resources)
    lines = []
    for name in resources:
        used = f"{amount(budget.spent[name])} spent, {amount(budget.reserved[name])} reserved"
        if name in budget.limit.resources:
            left = amount(budget.remaining[name])
            lines.append(f"{name}: {used} of {amount(budget.limit[name])} ({left} left)")
        else:
            lines.append(f"{name}: {used} (no limit)")
    return lines or ["nothing spent or reserved"]


def describe(subject: str, snapshot: Snapshot | None) -> str:
    """A goal's ID with the outcome it pursues, if the snapshot has it."""
    goal = None if snapshot is None else snapshot.goals.get(GoalId(subject))
    return subject if goal is None else f"{subject} ({goal.target_outcome!r})"


def headline(decision: Decision) -> str:
    target = decision.goal_id or decision.objective_id
    action = decision.action.value.replace("_", " ")
    return f"{action} {target}" if target else action


def _kind(alternative: Alternative) -> str:
    if alternative.selected:
        return "chosen"
    return "lower" if alternative.eligible else "excluded"


def render_decision(decision: Decision, snapshot: Snapshot | None = None) -> str:
    lines = [
        f"Decision {decision.id}: {headline(decision)}",
        f"  at {when(decision.decided_at)}, after event {decision.trigger}",
    ]
    if decision.snapshot_id is not None:
        lines.append(f"  made from snapshot {decision.snapshot_id}")
    lines += ["", f"Why: {decision.rationale}"]

    if decision.alternatives:
        lines += ["", "Considered:"]
        order = {"chosen": 0, "lower": 1, "excluded": 2}
        for alt in sorted(decision.alternatives, key=lambda a: order[_kind(a)]):
            label = f"[{_LABELS[_kind(alt)]}]".ljust(_WIDTH)
            lines.append(f"  {label} {describe(alt.subject, snapshot)}")
            pad = " " * (_WIDTH + 3)
            if not alt.selected:  # a chosen alternative's reason is the rationale above
                lines.append(f"{pad}{alt.reason}")
            if alt.urgency:
                lines.append(f"{pad}if delayed: {alt.urgency}")

    if decision.budgets:
        lines += ["", "Budgets when decided:"]
        for objective_id in sorted(decision.budgets):
            lines.append(f"  {objective_id}")
            lines += [f"    {line}" for line in render_budget(decision.budgets[objective_id])]
    return "\n".join(lines)
