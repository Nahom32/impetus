"""The stress-suite generator (``eval.stress``): deterministic per seed, and
every declared setting respected. How policies do on it is the experiment's
to say; here generated scenarios only have to run."""

from datetime import timedelta

import pytest

from impetus.eval import stress
from impetus.eval.metrics import measure
from impetus.eval.policies import AS_RUN, systems
from impetus.eval.scenario import START
from impetus.eval.simulate import simulate
from impetus.eval.stress import CASEWORK, EDITORIAL, Generated, generate
from impetus.runtime.build import build_parts
from impetus.runtime.config import parse

SEEDS = range(200)


@pytest.fixture(scope="module")
def generated() -> list[Generated]:
    return [generate(seed) for seed in SEEDS]


def test_a_seed_always_gives_the_same_scenario() -> None:
    for seed in (0, 1, 7, 1000):
        first, again = generate(seed), generate(seed)
        assert first.pieces == again.pieces
        assert first.actual == again.actual
        assert first.scenario.config == again.scenario.config
        assert [i.at for i in first.scenario.inputs] == [i.at for i in again.scenario.inputs]
    assert generate(0).pieces != generate(2).pieces


def test_the_declared_seed_ranges() -> None:
    assert (stress.PRIMARY_SEEDS.start, stress.PRIMARY_SEEDS.stop) == (0, 300)
    assert (stress.HELD_BACK_SEEDS.start, stress.HELD_BACK_SEEDS.stop) == (1000, 1100)


def test_the_steps_and_estimates_are_the_packs() -> None:
    from impetus.domains.casework.settings import Settings as CaseworkSettings
    from impetus.domains.casework.settings import steps as casework_steps
    from impetus.domains.editorial.settings import Settings as EditorialSettings
    from impetus.domains.editorial.settings import steps as editorial_steps

    for pack, steps, settings in (
        (EDITORIAL, editorial_steps, EditorialSettings()),
        (CASEWORK, casework_steps, CaseworkSettings()),
    ):
        for kind, mine in pack.steps.items():
            assert mine == steps(kind), kind
        for outcome, (duration, credits) in pack.estimates.items():
            cost = settings.costs[outcome]
            assert (cost["minutes"], cost["credits"]) == (duration.total_seconds() / 60, credits)


def test_the_pack_alternates_by_seed(generated: list[Generated]) -> None:
    for g in generated:
        assert g.pack is (EDITORIAL if g.seed % 2 == 0 else CASEWORK)


def test_three_to_six_objectives_of_the_packs_kinds(generated: list[Generated]) -> None:
    counts = {len(g.pieces) for g in generated}
    assert counts == {3, 4, 5, 6}
    for g in generated:
        assert {p.kind for p in g.pieces} <= set(g.pack.steps)
        assert len({p.objective for p in g.pieces}) == len(g.pieces)


def test_arrivals(generated: list[Generated]) -> None:
    for g in generated:
        first, *rest = g.pieces
        assert first.arrival == timedelta(0)
        for p in rest:
            assert timedelta(0) <= p.arrival <= stress.LATEST_ARRIVAL
            assert p.arrival % stress.ROUNDING == timedelta(0)


def test_priorities_are_mostly_one(generated: list[Generated]) -> None:
    priorities = [p.priority for g in generated for p in g.pieces]
    assert set(priorities) == {1, 2}
    share = priorities.count(2) / len(priorities)
    assert 0.1 < share < 0.3  # declared 0.2


def test_deadlines_give_1_2_to_4_times_the_estimated_work(generated: list[Generated]) -> None:
    half_step = stress.ROUNDING / 2
    for g in generated:
        for p in g.pieces:
            estimated, _ = g.pack.estimated(p.kind)
            assert estimated * 1.2 - half_step <= p.window <= estimated * 4.0 + half_step
            assert p.deadline % stress.ROUNDING == timedelta(0)


def test_budgets_are_twice_the_estimated_credits(generated: list[Generated]) -> None:
    for g in generated:
        for p in g.pieces:
            _, credits = g.pack.estimated(p.kind)
            assert p.budget == pytest.approx(2 * credits)


def test_actual_durations_err_by_10_to_50_percent_either_way(generated: list[Generated]) -> None:
    longer = shorter = 0
    for g in generated:
        assert set(g.actual) == set(g.pack.estimates)
        for outcome, actual in g.actual.items():
            ratio = actual / g.pack.estimates[outcome][0]
            assert 0.5 - 1e-9 <= ratio <= 1.5 + 1e-9
            assert abs(ratio - 1) >= 0.1 - 1e-9
            longer += ratio > 1
            shorter += ratio < 1
    assert longer
    assert shorter


def test_the_scenario_is_what_was_generated(generated: list[Generated]) -> None:
    for g in generated[:20]:
        config = parse(g.scenario.config)
        assert build_parts(config).domain is not None
        assert [o.id for o in config.objectives] == [p.objective for p in g.pieces]
        for objective, piece in zip(config.objectives, g.pieces, strict=True):
            assert objective.deadline == START + piece.deadline
            assert objective.priority == piece.priority
        assert [i.at for i in g.scenario.inputs] == [p.arrival for p in g.pieces]
        for outcome, actual in g.actual.items():
            assert g.scenario.script(outcome).latency == actual
        assert g.scenario.resume_latency == stress.RESUME_LATENCY


def test_feasibility_alone_uses_actual_durations() -> None:
    g = generate(3)
    for p in g.pieces:
        assert (p.objective in g.feasible_alone) == (g.actual_total(p.kind) <= p.window)


def test_generated_scenarios_run_end_to_end() -> None:
    made = systems({"impetus": AS_RUN})
    for seed in (0, 1, 2, 3):
        run = simulate(generate(seed).scenario, made["impetus"])
        assert set(run.deliveries) == {p.objective for p in generate(seed).pieces}
        measure(run)
