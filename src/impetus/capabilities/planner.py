"""Skill definitions in the form the host planner consumes.

The definitions are plain JSON, independent of any model provider; the execution
adapter translates them into its planner's tool format. Function skills become
callable tools; instruction skills become workflows the planner reads.
"""

from collections.abc import Iterable, Mapping
from typing import Any

from impetus.capabilities.registry import SkillRegistry
from impetus.capabilities.skill import Skill
from impetus.core.records import CapabilityKind, Objective

type SkillSpec = dict[str, Any]


def describe(skill: Skill) -> SkillSpec:
    """One skill as a JSON object."""
    spec: SkillSpec = {
        "name": skill.name,
        "kind": skill.kind.value,
        "description": skill.description,
        "estimated_cost": skill.estimated_cost.as_dict(),
        "preconditions": [p.description for p in skill.preconditions],
    }
    match skill.kind:
        case CapabilityKind.FUNCTION:
            spec["parameters"] = _thaw(skill.parameters)
        case CapabilityKind.INSTRUCTION:
            spec["instructions"] = skill.instructions
    return spec


def catalog(registry: SkillRegistry, objective: Objective | None = None) -> list[SkillSpec]:
    """Every skill, or only those usable for ``objective``, by name."""
    skills = registry if objective is None else registry.usable_for(objective)
    return [describe(skill) for skill in skills]


def render_instructions(skills: Iterable[Skill]) -> str:
    """Instruction skills as Markdown sections, for the planner's prompt."""
    sections = [
        f"## {skill.name}\n\n{skill.description}\n\n{skill.instructions.strip()}"
        for skill in skills
        if skill.kind is CapabilityKind.INSTRUCTION
    ]
    return "\n\n".join(sections)


def _thaw(value: Any) -> Any:
    """A mutable deep copy, so callers can't reach the skill's frozen schema."""
    if isinstance(value, Mapping):
        return {k: _thaw(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_thaw(v) for v in value]
    return value
