from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from impetus.core.budget import Budget, Usage
from impetus.core.clock import ManualClock, SystemClock
from impetus.core.ids import ObjectiveId
from impetus.core.records import DecisionAction
from impetus.events.sources.user import UserRequest
from impetus.execution.simulated import SimulatedExecutor
from impetus.runtime.build import build
from impetus.runtime.config import ConfigError, load, parse
from impetus.store.memory import MemoryGoalStore
from tests.factories import NOW

COMPARE = ObjectiveId("obj_compare")

CONFIG = f"""
[agent]
store = "impetus.db"
simulated_time = {NOW.isoformat()}

[[objectives]]
id = "obj_compare"
outcome = "compare three explainers"
principal = "alice"
budget = {{ gpu_hours = 10 }}

[motives]
enabled = ["resolve_blocker"]

[executor]
kind = "simulated"
latency_minutes = 30
cost = {{ gpu_hours = 1 }}

[domain]
pack = "tests.integration.runtime.sample_domain:pack"
"""


def test_a_configured_agent_runs_end_to_end(tmp_path: Path) -> None:
    (tmp_path / "agent.toml").write_text(CONFIG)
    runtime = build(load(tmp_path / "agent.toml"))
    try:
        assert isinstance(runtime.clock, ManualClock)
        assert runtime.clock.now() == NOW
        assert isinstance(runtime.executor, SimulatedExecutor)
        assert runtime.domain is not None
        assert runtime.domain.name == "sample"
        objective = runtime.store.snapshot().objective(COMPARE)
        assert objective.budget == Budget(limit=Usage(gpu_hours=10))
        assert objective.created_at == NOW

        [step] = runtime.agent.handle(
            UserRequest(principal="alice", text="validate runs", objective_id=COMPARE)
        )
        assert step.decision is not None
        assert step.decision.action is DecisionAction.DISPATCH
        runtime.agent.collect()
        runtime.clock.advance(timedelta(minutes=30))
        runtime.agent.collect()
        assert runtime.store.snapshot().objective(COMPARE).conclusion is not None
    finally:
        runtime.close()
    assert (tmp_path / "impetus.db").exists()


def test_rebuilding_keeps_recorded_objectives(tmp_path: Path) -> None:
    (tmp_path / "agent.toml").write_text(CONFIG)
    first = build(load(tmp_path / "agent.toml"))
    with first.store.transaction() as uow:
        o = uow.snapshot().objective(COMPARE)
        uow.save_objective(
            type(o)(
                **{
                    **{f: getattr(o, f) for f in o.__dataclass_fields__},
                    "budget": Budget(limit=Usage(gpu_hours=10), spent=Usage(gpu_hours=4)),
                }
            )
        )
    first.close()
    second = build(load(tmp_path / "agent.toml"))
    try:
        assert second.store.snapshot().objective(COMPARE).budget.spent == Usage(gpu_hours=4)
    finally:
        second.close()


def config(**sections: Any) -> Any:
    return parse({"objectives": [], **sections})


def test_overrides_and_defaults() -> None:
    store = MemoryGoalStore()
    runtime = build(config(), store=store)
    assert runtime.store is store
    assert isinstance(runtime.clock, SystemClock)
    assert runtime.executor is None
    runtime.close()


def test_domain_factories_take_options() -> None:
    runtime = build(
        config(
            domain={
                "pack": "tests.integration.runtime.sample_domain:configured",
                "options": {"flavour": "lime"},
            }
        ),
        store=MemoryGoalStore(),
    )
    assert runtime.domain is not None
    assert runtime.domain.name == "sample-lime"


@pytest.mark.parametrize(
    ("sections", "message"),
    [
        ({"domain": {"pack": "tests.integration.runtime.sample_domain:not_a_pack"}}, "DomainPack"),
        ({"domain": {"pack": "tests.integration.runtime.sample_domain:nope"}}, "no attribute"),
        ({"domain": {"pack": "no_such_module_xyz:pack"}}, "cannot import"),
        ({"domain": {"pack": "no-such-entry-point"}}, "no impetus.domains entry point"),
        (
            {
                "domain": {
                    "pack": "tests.integration.runtime.sample_domain:pack",
                    "options": {"x": 1},
                }
            },
            "takes no options",
        ),
        ({"motives": {"enabled": ["curiosity"]}}, "unknown built-in motive 'curiosity'"),
        ({"motives": {"enabled": ["evidence_check"]}}, "attributes must name at least one"),
        (
            {"motives": {"enabled": ["resolve_blocker"], "resolve_blocker": {"colour": 1}}},
            r"unknown key\(s\) in motives.resolve_blocker",
        ),
        ({"executor": {"kind": "simulated", "latency": 3}}, r"\['latency'\]"),
        (
            {
                "executor": {
                    "kind": "factory",
                    "target": "tests.integration.runtime.test_build:make_nothing",
                }
            },
            "returned no Executor",
        ),
        (
            {"skills": [{"name": "1bad", "description": "x"}]},
            "skill 1bad: skill name",
        ),
    ],
)
def test_build_errors_name_the_problem(sections: dict[str, Any], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        build(config(**sections), store=MemoryGoalStore())


def test_an_executor_factory(tmp_path: Path) -> None:
    runtime = build(
        config(
            executor={
                "kind": "factory",
                "target": "tests.integration.runtime.test_build:make_executor",
                "latency": 5,
            }
        ),
        store=MemoryGoalStore(),
        clock=ManualClock(NOW),
    )
    assert isinstance(runtime.executor, SimulatedExecutor)
    assert runtime.executor.name == "made-5"


def make_executor(clock: Any, options: dict[str, Any]) -> SimulatedExecutor:
    return SimulatedExecutor(clock, name=f"made-{options['latency']}")


def test_motives_and_skills_are_registered() -> None:
    runtime = build(
        config(
            skills=[{"name": "validate", "description": "check", "cost": {"gpu_hours": 1}}],
            motives={
                "enabled": ["resolve_blocker", "evidence_check"],
                "evidence_check": {"attributes": ["eval_split"]},
            },
        ),
        store=MemoryGoalStore(),
    )
    assert sorted(m.name for m in runtime.agent.motives) == ["evidence_check", "resolve_blocker"]
    assert [c.name for c in runtime.agent.capabilities.available()] == ["validate"]


def make_nothing(clock: Any, options: dict[str, Any]) -> object:
    return object()


def test_a_model_executor_uses_the_configured_model() -> None:
    from impetus.execution.host import HostExecutor
    from tests.fakes import FakeModelClient

    model = FakeModelClient.always("done")
    runtime = build(config(executor={"kind": "model"}), store=MemoryGoalStore(), model=model)
    assert isinstance(runtime.executor, HostExecutor)
    assert runtime.executor.name == "model"


def test_a_model_is_needed_but_not_configured() -> None:
    with pytest.raises(ConfigError, match=r"no \[model\] table"):
        build(config(executor={"kind": "model"}), store=MemoryGoalStore())
    with pytest.raises(ConfigError, match=r"no \[embedder\] table"):
        build(config(interpretation={"enabled": True, "matcher": True}), store=MemoryGoalStore())
