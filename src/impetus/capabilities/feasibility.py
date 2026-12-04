"""Answers "can this candidate use its required capability, and at what cost?"."""

from collections.abc import Callable, Set

from impetus.capabilities.skill import Skill, SkillContext
from impetus.core.records import (
    Feasibility,
    FeasibilityProblem,
    Goal,
    Infeasibility,
    Objective,
    Proposal,
)
from impetus.core.snapshot import Snapshot

type Grants = Set[str] | Callable[[Objective], Set[str]]
"""Permissions the agent holds: fixed, or depending on the objective being served
(e.g. on who authorized it)."""


def granted(grants: Grants, objective: Objective) -> Set[str]:
    return grants(objective) if callable(grants) else grants


def assess(
    skill: Skill | None,
    candidate: Proposal | Goal,
    snapshot: Snapshot,
    grants: Grants,
) -> Feasibility:
    """Check every requirement and report all that fail.

    A precondition whose check raises counts as unmet: the condition could not
    be confirmed.
    """
    name = candidate.required_capability
    if skill is None:
        return Feasibility(
            capability=name,
            estimated_cost=None,
            problems=(_problem(Infeasibility.UNKNOWN_CAPABILITY, f"no capability named {name}"),),
        )
    objective = snapshot.objectives.get(candidate.objective_id)
    if objective is None:
        return Feasibility(
            capability=name,
            estimated_cost=skill.estimated_cost,
            problems=(
                _problem(
                    Infeasibility.UNKNOWN_OBJECTIVE,
                    f"objective {candidate.objective_id} is not in the snapshot",
                ),
            ),
        )

    problems: list[FeasibilityProblem] = []
    if not objective.permits(name):
        problems.append(
            _problem(Infeasibility.NOT_PERMITTED, f"objective {objective.id} does not allow {name}")
        )
    if missing := sorted(skill.permissions - granted(grants, objective)):
        problems.append(
            _problem(Infeasibility.PERMISSION_DENIED, f"{name} needs {', '.join(missing)}")
        )
    context = SkillContext(candidate=candidate, objective=objective, snapshot=snapshot)
    for precondition in skill.preconditions:
        try:
            holds = precondition.check(context)
            detail = f"not met: {precondition.description}"
        except Exception as exc:
            holds = False
            detail = f"could not check: {precondition.description} ({type(exc).__name__}: {exc})"
        if not holds:
            problems.append(_problem(Infeasibility.PRECONDITION_UNMET, detail))
    return Feasibility(
        capability=name, estimated_cost=skill.estimate(context), problems=tuple(problems)
    )


def _problem(kind: Infeasibility, detail: str) -> FeasibilityProblem:
    return FeasibilityProblem(kind=kind, detail=detail)
