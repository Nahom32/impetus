"""Shared builders for arbiter tests."""

from typing import Any

from impetus.capabilities.registry import SkillRegistry
from impetus.capabilities.skill import Skill
from impetus.core.budget import Usage
from impetus.core.records import CapabilityKind


def skill(name: str = "validate", cost: Usage | None = None, **overrides: Any) -> Skill:
    fields: dict[str, Any] = {
        "name": name,
        "kind": CapabilityKind.FUNCTION,
        "description": f"{name} things",
        "estimated_cost": cost or Usage(),
    }
    return Skill(**(fields | overrides))


def registry(*skills: Skill, grants: frozenset[str] = frozenset()) -> SkillRegistry:
    return SkillRegistry(skills or (skill(),), grants=grants)
