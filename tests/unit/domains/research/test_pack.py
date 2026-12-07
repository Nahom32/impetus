from typing import Any

import pytest

from impetus.capabilities.registry import SkillRegistry
from impetus.core.budget import Usage
from impetus.core.protocols import Motive
from impetus.domains.research import Settings, pack
from impetus.domains.research.skills import skills
from impetus.runtime.build import build
from impetus.runtime.config import ConfigError, parse
from impetus.runtime.domain import DomainPack
from impetus.store.memory import MemoryGoalStore
from tests.factories import proposal
from tests.unit.domains.research.helpers import state


def test_loads_from_configuration() -> None:
    config = parse(
        {
            "domain": {
                "pack": "impetus.domains.research",
                "options": {"explainers": ["GNNExplainer", "PGExplainer"]},
            }
        }
    )
    runtime = build(config, store=MemoryGoalStore())
    assert isinstance(runtime.domain, DomainPack)
    assert runtime.domain.name == "research"
    assert [c.name for c in runtime.agent.capabilities.available()] == [
        "extend_comparison",
        "paper_search",
        "rerun_explainer",
        "run_explainer",
        "validate",
    ]
    assert sorted(m.name for m in runtime.agent.motives) == [
        "comparison_progress",
        "corrective_rerun",
        "evidence_check",
        "explainer_discovery",
        "plan_comparison",
    ]
    assert all(isinstance(m, Motive) for m in runtime.domain.motives)
    assert runtime.domain.completion is not None
    assert runtime.domain.delivery is not None


def test_settings() -> None:
    settings = Settings.parse(
        {"explainers": ["X", "Y"], "run_cost": {"gpu_hours": 2}, "attribute": "split"}
    )
    assert settings.explainers == ("X", "Y")
    assert settings.run_cost == Usage(gpu_hours=2)
    assert settings.validate_cost == Usage(minutes=45)
    assert Settings.parse({}) == Settings()


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"explainers": ["A", "A"]}, "lists an explainer twice"),
        ({"run_cost": {"gpu_hours": -1}}, "non-negative"),
        ({"colour": "red"}, r"unknown key\(s\) in domain.options"),
    ],
)
def test_bad_options(options: dict[str, Any], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        pack(options)


def test_adding_an_explainer_needs_approval_the_agent_lacks_by_default() -> None:
    extend = proposal("add explainer D to the comparison", required_capability="extend_comparison")
    snap = state()
    denied = SkillRegistry(skills(Settings())).assess(extend, snap)
    assert [p.detail for p in denied.problems] == ["extend_comparison needs user_approval"]
    approved = SkillRegistry(skills(Settings()), grants=frozenset({"user_approval"}))
    assert approved.assess(extend, snap).feasible


def test_the_agents_own_work_holds_the_foreground_only_when_asked() -> None:
    def foreground(settings: Settings) -> list[str]:
        return sorted(s.name for s in skills(settings) if s.foreground)

    assert foreground(Settings()) == []
    assert foreground(Settings.parse({"foreground": True})) == ["paper_search", "validate"]


def test_an_objective_can_compare_its_own_explainers() -> None:
    settings = Settings.parse({"explainers": ["A", "B"], "comparisons": {"obj_2": ["D", "E"]}})
    assert settings.explainers_for("obj_2") == ("D", "E")
    assert settings.explainers_for("obj_1") == ("A", "B")


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"comparisons": {"obj_2": []}}, "must list each explainer once"),
        ({"comparisons": {"obj_2": ["D", "D"]}}, "must list each explainer once"),
        ({"comparisons": {"obj_2": "D"}}, "must be a list of text"),
        ({"foreground": "yes"}, "must be true or false"),
    ],
)
def test_bad_comparison_options(options: dict[str, Any], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        pack(options)
