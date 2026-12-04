"""Reserving, keeping, and releasing a goal's allowance.

A goal's allowance is capacity reserved from its objective's budget:

- reserved when the goal becomes Active, enough for its estimated cost (an
  allowance it already holds counts, so only the difference is reserved);
- kept while any of its jobs is running, whatever state the goal moves to,
  because the job's final usage is not known yet;
- settled against actual usage when an attempt's final outcome arrives (the
  event adapter does this, see ``events.apply``);
- released, whatever is left, once the goal is idle: no jobs running and not
  Active.
"""

from dataclasses import replace

from impetus.core.budget import Allowance, Usage
from impetus.core.records import Goal, Objective


def reserve(objective: Objective, goal: Goal) -> tuple[Objective, Allowance]:
    """Top the goal's allowance up to its estimated cost.

    Raises ``BudgetExceededError`` if the objective can't afford the difference.
    """
    held = Usage() if goal.allowance is None else goal.allowance.amount
    top_up = goal.estimated_cost.saturating_sub(held)
    budget = objective.budget.reserve(top_up)
    return replace(objective, budget=budget), Allowance(goal_id=goal.id, amount=held + top_up)


def release_if_idle(objective: Objective, goal: Goal) -> tuple[Objective, Goal]:
    """Return an idle goal's allowance to the budget; a running job keeps it held."""
    if goal.allowance is None or goal.outstanding_jobs:
        return objective, goal
    budget = objective.budget.release(goal.allowance.amount)
    return replace(objective, budget=budget), replace(goal, allowance=None)
