import json
from typing import Any

from impetus.capabilities.planner import catalog, describe, render_instructions
from impetus.capabilities.registry import SkillRegistry
from impetus.capabilities.skill import Precondition, Skill
from impetus.core.budget import Usage
from impetus.core.records import CapabilityKind
from tests.factories import objective

SCHEMA = {"type": "object", "properties": {"run_id": {"type": "string"}}, "required": ["run_id"]}


def function(name: str = "validate", **overrides: Any) -> Skill:
    fields: dict[str, Any] = {
        "name": name,
        "kind": CapabilityKind.FUNCTION,
        "description": f"{name} things",
        "estimated_cost": Usage(gpu_hours=1),
        "parameters": SCHEMA,
    }
    return Skill(**(fields | overrides))


def instruction(name: str = "compare", **overrides: Any) -> Skill:
    fields: dict[str, Any] = {
        "name": name,
        "kind": CapabilityKind.INSTRUCTION,
        "description": "Compare explainers fairly",
        "estimated_cost": Usage(),
        "instructions": "1. Check splits match.\n2. Tabulate fidelity.\n",
    }
    return Skill(**(fields | overrides))


def test_describe_function_skill() -> None:
    spec = describe(function(preconditions=(Precondition("runs finished", lambda _: True),)))
    assert spec == {
        "name": "validate",
        "kind": "function",
        "description": "validate things",
        "estimated_cost": {"gpu_hours": 1.0},
        "preconditions": ["runs finished"],
        "parameters": SCHEMA,
    }
    json.dumps(spec)


def test_describe_instruction_skill() -> None:
    spec = describe(instruction())
    assert spec["kind"] == "instruction"
    assert spec["instructions"].startswith("1. Check splits match.")
    assert "parameters" not in spec


def test_described_schema_is_a_detached_copy() -> None:
    skill = function()
    spec = describe(skill)
    spec["parameters"]["properties"]["run_id"]["type"] = "integer"
    assert describe(skill)["parameters"] == SCHEMA


def test_catalog_lists_every_skill_by_name() -> None:
    registry = SkillRegistry([function("validate"), instruction("compare")])
    assert [s["name"] for s in catalog(registry)] == ["compare", "validate"]


def test_catalog_for_objective_hides_unusable_skills() -> None:
    registry = SkillRegistry(
        [
            function("validate"),
            function("search"),
            function("launch", permissions=frozenset({"cluster"})),
        ],
        grants=frozenset(),
    )
    scoped = objective(permitted_capabilities=frozenset({"validate", "launch"}))
    assert [s["name"] for s in catalog(registry, scoped)] == ["validate"]
    assert [s["name"] for s in catalog(registry, objective())] == ["search", "validate"]


def test_render_instructions_includes_only_instruction_skills() -> None:
    text = render_instructions([function(), instruction("compare"), instruction("report")])
    assert text.startswith("## compare\n\nCompare explainers fairly\n\n1. Check splits match.")
    assert "## report" in text
    assert "validate" not in text


def test_render_instructions_with_none() -> None:
    assert render_instructions([function()]) == ""
