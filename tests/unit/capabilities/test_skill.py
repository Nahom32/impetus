from typing import Any

import pytest

from impetus.capabilities.skill import EMPTY_PARAMETERS, Precondition, Skill, SkillContext
from impetus.core.budget import Usage
from impetus.core.records import Capability, CapabilityKind
from impetus.core.snapshot import Snapshot
from tests.factories import NOW, objective, proposal

SCHEMA = {"type": "object", "properties": {"run_id": {"type": "string"}}, "required": ["run_id"]}


def skill(**overrides: Any) -> Skill:
    fields: dict[str, Any] = {
        "name": "validate",
        "kind": CapabilityKind.FUNCTION,
        "description": "Validate finished runs",
        "estimated_cost": Usage(gpu_hours=1),
    }
    return Skill(**(fields | overrides))


def context() -> SkillContext:
    return SkillContext(
        candidate=proposal(),
        objective=objective(),
        snapshot=Snapshot(taken_at=NOW, objectives=[objective()], goals=[]),
    )


def test_capability_view() -> None:
    downloaded = Precondition("dataset is downloaded", lambda _: True)
    s = skill(permissions=frozenset({"gpu"}), preconditions=(downloaded,))
    assert s.capability == Capability(
        name="validate",
        kind=CapabilityKind.FUNCTION,
        description="Validate finished runs",
        estimated_cost=Usage(gpu_hours=1),
        permissions=frozenset({"gpu"}),
        preconditions=("dataset is downloaded",),
    )
    assert not s.capability.foreground
    assert skill(foreground=True).capability.foreground


def test_fixed_estimate() -> None:
    assert skill().estimate(context()) == Usage(gpu_hours=1)


def test_estimator_refines_the_estimate() -> None:
    per_check = skill(estimator=lambda ctx: Usage(gpu_hours=len(ctx.candidate.evidence) * 0.5))
    assert per_check.estimate(context()) == Usage(gpu_hours=0.5)


@pytest.mark.parametrize("name", ["validate", "run_explainer", "paper-search", "A1", "a" * 64])
def test_valid_names(name: str) -> None:
    assert skill(name=name).name == name


@pytest.mark.parametrize("name", ["", "1st", "_x", "has space", "dotted.name", "a" * 65])
def test_invalid_names(name: str) -> None:
    with pytest.raises(ValueError, match="must start with a letter"):
        skill(name=name)


def test_description_required() -> None:
    with pytest.raises(ValueError, match="description"):
        skill(description="  ")


def test_instruction_skill_needs_instructions() -> None:
    with pytest.raises(ValueError, match="needs instructions"):
        skill(kind=CapabilityKind.INSTRUCTION)
    ok = skill(kind=CapabilityKind.INSTRUCTION, instructions="1. Load runs. 2. Compare splits.")
    assert ok.capability.kind is CapabilityKind.INSTRUCTION


def test_function_parameters_must_be_an_object_schema() -> None:
    with pytest.raises(ValueError, match="object schema"):
        skill(parameters={"type": "string"})
    assert dict(skill().parameters) == dict(EMPTY_PARAMETERS)


def test_parameters_must_be_json() -> None:
    with pytest.raises(ValueError, match="must be JSON"):
        skill(parameters={"type": "object", "default": object()})


def test_parameters_are_copied_and_read_only() -> None:
    schema: dict[str, Any] = {**SCHEMA, "properties": {"run_id": {"type": "string"}}}
    s = skill(parameters=schema)
    schema["properties"]["run_id"]["type"] = "integer"
    assert s.parameters["properties"]["run_id"]["type"] == "string"
    with pytest.raises(TypeError):
        s.parameters["type"] = "array"  # type: ignore[index]


def test_precondition_needs_a_description() -> None:
    with pytest.raises(ValueError, match="description"):
        Precondition(" ", lambda _: True)
