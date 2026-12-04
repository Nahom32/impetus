"""Why a candidate can't run: each kind of problem, alone and together.

Uses the research example: running an explainer needs cluster access and a
downloaded dataset.
"""

from dataclasses import dataclass, field

import pytest

from impetus.capabilities.planner import catalog
from impetus.capabilities.registry import SkillRegistry
from impetus.capabilities.skill import Precondition, Skill, SkillContext
from impetus.core.budget import Usage
from impetus.core.records import CapabilityKind, Feasibility, Infeasibility, Proposal
from impetus.core.snapshot import Snapshot
from tests.factories import NOW, evidence, objective, proposal


def dataset_downloaded(ctx: SkillContext) -> bool:
    return "dataset_downloaded" in ctx.objective.scope


def splits_identified(ctx: SkillContext) -> bool:
    return any("split" in ref for e in ctx.candidate.evidence for ref in e.refs)


RUN_EXPLAINER = Skill(
    name="run_explainer",
    kind=CapabilityKind.FUNCTION,
    description="Run an explainer on the benchmark",
    estimated_cost=Usage(gpu_hours=4),
    permissions=frozenset({"cluster", "datasets"}),
    preconditions=(
        Precondition("the evaluation dataset is downloaded", dataset_downloaded),
        Precondition("the evaluation splits are identified", splits_identified),
    ),
)


@dataclass(frozen=True)
class Case:
    capability: str = "run_explainer"
    grants: frozenset[str] = frozenset({"cluster", "datasets"})
    permitted: frozenset[str] | None = None
    scope: str = "benchmark, dataset_downloaded"
    refs: tuple[str, ...] = ("split-a",)
    expected: list[Infeasibility] = field(default_factory=list)
    details: list[str] = field(default_factory=list)


CASES = {
    "feasible": Case(),
    "missing capability": Case(
        capability="train_model",
        expected=[Infeasibility.UNKNOWN_CAPABILITY],
        details=["no capability named train_model"],
    ),
    "one permission denied": Case(
        grants=frozenset({"datasets"}),
        expected=[Infeasibility.PERMISSION_DENIED],
        details=["run_explainer needs cluster"],
    ),
    "every permission denied": Case(
        grants=frozenset(),
        expected=[Infeasibility.PERMISSION_DENIED],
        details=["run_explainer needs cluster, datasets"],
    ),
    "not permitted by the objective": Case(
        permitted=frozenset({"validate"}),
        expected=[Infeasibility.NOT_PERMITTED],
        details=["objective obj_compare does not allow run_explainer"],
    ),
    "precondition unmet": Case(
        scope="benchmark",
        expected=[Infeasibility.PRECONDITION_UNMET],
        details=["not met: the evaluation dataset is downloaded"],
    ),
    "precondition depends on the candidate's evidence": Case(
        refs=(),
        expected=[Infeasibility.PRECONDITION_UNMET],
        details=["not met: the evaluation splits are identified"],
    ),
    "every problem at once": Case(
        grants=frozenset(),
        permitted=frozenset(),
        scope="benchmark",
        refs=(),
        expected=[
            Infeasibility.NOT_PERMITTED,
            Infeasibility.PERMISSION_DENIED,
            Infeasibility.PRECONDITION_UNMET,
            Infeasibility.PRECONDITION_UNMET,
        ],
    ),
}


def candidate(case: Case) -> Proposal:
    return proposal(
        "run the third explainer",
        required_capability=case.capability,
        evidence=(evidence("third run queued", refs=case.refs),),
    )


def run(case: Case) -> Feasibility:
    obj = objective(scope=case.scope, permitted_capabilities=case.permitted)
    snapshot = Snapshot(taken_at=NOW, objectives=[obj], goals=[])
    registry = SkillRegistry([RUN_EXPLAINER], grants=case.grants)
    return registry.assess(candidate(case), snapshot)


@pytest.mark.parametrize("case", CASES.values(), ids=CASES.keys())
def test_feasibility(case: Case) -> None:
    result = run(case)
    assert [p.kind for p in result.problems] == case.expected
    assert result.feasible is (not case.expected)
    if case.details:
        assert [p.detail for p in result.problems] == case.details


@pytest.mark.parametrize("case", CASES.values(), ids=CASES.keys())
def test_cost_is_reported_whenever_the_capability_exists(case: Case) -> None:
    result = run(case)
    exists = case.capability == RUN_EXPLAINER.name
    assert result.estimated_cost == (Usage(gpu_hours=4) if exists else None)


def test_planner_is_not_shown_skills_it_cannot_use() -> None:
    registry = SkillRegistry([RUN_EXPLAINER], grants=frozenset({"datasets"}))
    assert catalog(registry, objective()) == []
    registry = SkillRegistry([RUN_EXPLAINER], grants=frozenset({"cluster", "datasets"}))
    assert [s["name"] for s in catalog(registry, objective())] == ["run_explainer"]
