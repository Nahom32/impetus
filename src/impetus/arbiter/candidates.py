"""The work the arbiter chooses between: open goals and fresh proposals."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from impetus.core.budget import Usage
from impetus.core.ids import DedupKey, GoalId
from impetus.core.lifecycle import GoalState
from impetus.core.records import Goal, Objective, Proposal
from impetus.core.snapshot import Snapshot

RUNNABLE = frozenset({GoalState.CANDIDATE, GoalState.READY, GoalState.ACTIVE})
"""Goals that could be worked on now; Blocked and Suspended goals wait to be woken."""


@dataclass(frozen=True, slots=True)
class Candidate:
    """A goal, or a proposal not yet adopted, that the arbiter could pick.

    A proposal for an outcome that already has an open goal is folded into that
    goal (``proposal`` is kept, ``goal`` is the existing goal), so the same work
    is never considered twice.
    """

    objective: Objective
    goal: Goal | None = None
    proposal: Proposal | None = None

    def __post_init__(self) -> None:
        if self.goal is None and self.proposal is None:
            raise ValueError("a candidate needs a goal or a proposal")

    @property
    def work(self) -> Goal | Proposal:
        """What feasibility and cost are assessed on."""
        if self.goal is None:
            assert self.proposal is not None
            return self.proposal
        if self.proposal is None:
            return self.goal
        return replace(self.goal, unlocks=self.goal.unlocks | self.proposal.unlocks)

    @property
    def subject(self) -> GoalId | DedupKey:
        return self.goal.id if self.goal is not None else self.work.dedup_key

    @property
    def is_active(self) -> bool:
        return self.goal is not None and self.goal.state is GoalState.ACTIVE

    @property
    def outcome(self) -> str:
        return self.work.target_outcome

    @property
    def unlocks(self) -> frozenset[str]:
        return self.work.unlocks

    @property
    def held(self) -> Usage:
        """Capacity this candidate already holds in reserve."""
        if self.goal is None or self.goal.allowance is None:
            return Usage()
        return self.goal.allowance.amount


@dataclass(frozen=True, slots=True)
class Waiting:
    """An open goal that is not a candidate now, and why."""

    goal: Goal
    reason: str


def gather(
    snapshot: Snapshot,
    proposals: Sequence[Proposal],
    *,
    foreground: Callable[[Goal], bool] = lambda goal: False,
) -> tuple[list[Candidate], list[Waiting]]:
    """Runnable goals plus new proposals, and the open goals that must wait.

    An Active goal with jobs running is waiting on an external event, so it is
    listed as waiting: other work can run meanwhile, and the commitment manager
    blocks it on its jobs. Foreground work is the exception: the agent is doing
    it, so it stays the active candidate, and replacing it means interrupting it.

    Concluded objectives take no more work, so their goals and proposals are
    left out entirely.
    """
    by_goal: dict[GoalId, Proposal] = {}
    fresh: list[Proposal] = []
    for proposal in proposals:
        existing = snapshot.open_goal_for(proposal.dedup_key)
        if existing is None:
            fresh.append(proposal)
        else:
            by_goal.setdefault(existing.id, proposal)

    candidates: list[Candidate] = []
    waiting: list[Waiting] = []
    for goal in sorted(snapshot.open_goals(), key=lambda g: g.id):
        if snapshot.objective(goal.objective_id).concluded:
            continue
        if goal.state is GoalState.ACTIVE and goal.outstanding_jobs and not foreground(goal):
            jobs = ", ".join(sorted(goal.outstanding_jobs))
            waiting.append(Waiting(goal, f"active; waiting on its running jobs ({jobs})"))
        elif goal.state in RUNNABLE:
            candidates.append(
                Candidate(snapshot.objective(goal.objective_id), goal, by_goal.get(goal.id))
            )
        else:
            waiting.append(Waiting(goal, f"{goal.state}; waiting to be woken"))
    for proposal in fresh:
        objective = snapshot.objectives.get(proposal.objective_id)
        if objective is not None and not objective.concluded:
            candidates.append(Candidate(objective, proposal=proposal))
    return candidates, waiting
