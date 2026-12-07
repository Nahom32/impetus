from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from impetus.core.budget import Usage
from impetus.core.records import AuthorityKind, CapabilityKind
from impetus.runtime.config import ConfigError, load, parse

EXAMPLE = """
[agent]
store = "data/impetus.db"
max_attempts = 2
deadline_warning_minutes = 20
grants = ["cluster"]

[[objectives]]
id = "obj_compare"
outcome = "compare three temporal graph explainers"
principal = "alice"
priority = 2
deadline = 2026-01-01T13:00:00Z
budget = { gpu_hours = 10, minutes = 600 }
permitted_capabilities = ["validate", "run_explainer"]

[[skills]]
name = "validate"
description = "check finished runs for consistency"
cost = { gpu_hours = 1, minutes = 45 }

[[skills]]
name = "triage"
kind = "instruction"
description = "triage a failure"
instructions = "read the logs, then classify"
permissions = ["logs"]
foreground = true

[motives]
enabled = ["resolve_blocker", "evidence_check"]
evidence_check = { attributes = ["eval_split"] }

[executor]
kind = "simulated"
latency_minutes = 30

[domain]
pack = "research"
options = { explainers = 3 }

[interpretation]
enabled = false
"""


def test_reads_every_section(tmp_path: Path) -> None:
    path = tmp_path / "agent.toml"
    path.write_text(EXAMPLE)
    config = load(path)

    assert config.store == tmp_path / "data/impetus.db"
    assert config.max_attempts == 2
    assert config.deadline_warning == timedelta(minutes=20)
    assert config.grants == {"cluster"}
    [objective] = config.objectives
    assert objective.id == "obj_compare"
    assert objective.priority == 2
    assert objective.authority is AuthorityKind.USER
    assert objective.deadline == datetime(2026, 1, 1, 13, tzinfo=UTC)
    assert objective.budget == Usage(gpu_hours=10, minutes=600)
    assert objective.permitted_capabilities == frozenset({"validate", "run_explainer"})
    validate, triage = config.skills
    assert validate.cost == Usage(gpu_hours=1, minutes=45)
    assert validate.kind is CapabilityKind.FUNCTION
    assert triage.kind is CapabilityKind.INSTRUCTION
    assert (validate.foreground, triage.foreground) == (False, True)
    assert triage.permissions == {"logs"}
    assert config.motives.enabled == ("resolve_blocker", "evidence_check")
    assert config.motives.options == {"evidence_check": {"attributes": ["eval_split"]}}
    assert config.executor.kind == "simulated"
    assert config.executor.options == {"latency_minutes": 30}
    assert config.domain is not None
    assert (config.domain.pack, dict(config.domain.options)) == ("research", {"explainers": 3})
    assert config.interpretation == {"enabled": False}


def test_an_empty_configuration_has_defaults() -> None:
    config = parse({}, base=Path("/srv"))
    assert config.store == Path("/srv/impetus.db")
    assert config.objectives == ()
    assert config.skills == ()
    assert config.executor.kind == "none"
    assert config.domain is None
    assert config.simulated_time is None
    assert config.interpretation == {}
    assert config.switch_margin is None


@pytest.mark.parametrize("minutes", [0, 45, 12.5])
def test_the_switch_margin_is_read_in_minutes(minutes: float) -> None:
    config = parse({"agent": {"switch_margin_minutes": minutes}})
    assert config.switch_margin == timedelta(minutes=minutes)


def objective(**overrides: Any) -> dict[str, Any]:
    return {"id": "o", "outcome": "x", "principal": "p", "budget": {"usd": 1}} | overrides


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"agnet": {}}, r"unknown key\(s\) in the configuration: \['agnet'\]"),
        ({"agent": {"max_attempts": 0}}, "agent.max_attempts must be at least 1"),
        ({"agent": {"max_attempts": "3"}}, "agent.max_attempts must be a whole number"),
        ({"agent": {"simulated_time": "2026-01-01T12:00:00"}}, "with a UTC offset"),
        ({"agent": {"simulated_time": "noon"}}, "must be a date and time"),
        ({"agent": {"switch_margin_minutes": -5}}, "switch_margin_minutes must be a non-negative"),
        (
            {"agent": {"switch_margin_minutes": "30"}},
            "switch_margin_minutes must be a non-negative",
        ),
        ({"objectives": [{"id": "o"}]}, r"objectives\[0\].outcome is required"),
        ({"objectives": [objective(budget={"usd": -1})]}, "non-negative numbers"),
        ({"objectives": [objective(authority="boss")]}, "must be one of user, policy"),
        ({"objectives": [objective(), objective()]}, "objective ids must be unique"),
        ({"objectives": [objective(colour="red")]}, r"\['colour'\]"),
        ({"skills": [{"name": "a"}]}, r"skills\[0\].description is required"),
        ({"skills": {"name": "a"}}, "must be an array of tables"),
        ({"motives": {"enabled": "resolve_blocker"}}, "must be a list of text"),
        ({"executor": {"kind": "magic"}}, "executor.kind must be"),
        ({"domain": {}}, "domain.pack is required"),
    ],
)
def test_invalid_configurations_name_the_problem(data: dict[str, Any], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        parse(data)


def test_missing_and_malformed_files(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="no configuration at"):
        load(tmp_path / "missing.toml")
    bad = tmp_path / "bad.toml"
    bad.write_text("[agent\n")
    with pytest.raises(ConfigError, match=r"bad\.toml"):
        load(bad)
