import pytest

from impetus.capabilities.registry import DuplicateSkillError, SkillRegistry, UnknownSkillError
from impetus.capabilities.skill import Skill
from impetus.core.budget import Usage
from impetus.core.protocols import CapabilityRegistry
from impetus.core.records import CapabilityKind
from tests.factories import objective


def skill(name: str, cost: float = 1) -> Skill:
    return Skill(
        name=name,
        kind=CapabilityKind.FUNCTION,
        description=f"does {name}",
        estimated_cost=Usage(gpu_hours=cost),
    )


def test_satisfies_the_core_protocol() -> None:
    assert isinstance(SkillRegistry(), CapabilityRegistry)


def test_register_and_look_up() -> None:
    registry = SkillRegistry()
    validate = skill("validate")
    registry.register(validate)
    assert "validate" in registry
    assert registry.skill("validate") is validate
    assert registry.require("validate") is validate
    assert registry.get("validate") == validate.capability


def test_lookup_of_missing_skill() -> None:
    registry = SkillRegistry()
    assert registry.skill("nope") is None
    assert registry.get("nope") is None
    assert "nope" not in registry
    with pytest.raises(UnknownSkillError, match="nope"):
        registry.require("nope")


def test_available_lists_capabilities_by_name() -> None:
    registry = SkillRegistry([skill("search"), skill("validate"), skill("run_explainer")])
    assert [c.name for c in registry.available()] == ["run_explainer", "search", "validate"]
    assert [s.name for s in registry] == ["run_explainer", "search", "validate"]
    assert len(registry) == 3


def test_duplicate_name_refused() -> None:
    registry = SkillRegistry([skill("validate")])
    with pytest.raises(DuplicateSkillError, match="already registered"):
        registry.register(skill("validate", cost=2))
    assert registry.require("validate").estimated_cost == Usage(gpu_hours=1)


def test_replace_installs_a_new_version() -> None:
    registry = SkillRegistry([skill("validate")])
    registry.register(skill("validate", cost=2), replace=True)
    assert registry.require("validate").estimated_cost == Usage(gpu_hours=2)


def test_register_all_is_all_or_nothing() -> None:
    registry = SkillRegistry([skill("validate")])
    with pytest.raises(DuplicateSkillError, match="already registered"):
        registry.register_all([skill("search"), skill("validate")])
    with pytest.raises(DuplicateSkillError, match="more than once"):
        registry.register_all([skill("search"), skill("search")])
    assert "search" not in registry


def test_unregister() -> None:
    registry = SkillRegistry([skill("validate")])
    removed = registry.unregister("validate")
    assert removed.name == "validate"
    assert "validate" not in registry
    with pytest.raises(UnknownSkillError):
        registry.unregister("validate")


def test_views_cannot_change_the_registry() -> None:
    registry = SkillRegistry([skill("validate")])
    listed = registry.available()
    assert isinstance(listed, list)
    listed.clear()
    assert len(registry.available()) == 1


def test_usable_for_objective() -> None:
    gated = Skill(
        name="launch",
        kind=CapabilityKind.FUNCTION,
        description="launch a run",
        estimated_cost=Usage(gpu_hours=4),
        permissions=frozenset({"cluster"}),
    )
    registry = SkillRegistry([skill("validate"), gated], grants=frozenset({"cluster"}))
    assert [s.name for s in registry.usable_for(objective())] == ["launch", "validate"]
    scoped = objective(permitted_capabilities=frozenset({"validate"}))
    assert [s.name for s in registry.usable_for(scoped)] == ["validate"]
