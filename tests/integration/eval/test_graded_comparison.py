"""The comparison of the graded-selection test (``eval.graded``): paired
differences, bootstrap intervals, held-out regressions, and the bar.

Hand-made runs check the arithmetic; real runs only check structure. How the
policies compare is the experiment's to say, not these tests'.
"""

from collections.abc import Sequence

import pytest

from impetus.eval.graded import (
    AS_IT_IS,
    INFORMED_DISCRETE,
    INFORMED_GRADED,
    HeldOut,
    Measured,
    bar,
    bootstrap,
    evaluate_stress,
    held_out,
    paired,
    regressions,
)
from impetus.eval.policies import GRADED_CELLS, GRADED_POLICIES


def runs(
    policy: str, unwarranted: Sequence[int], missed: Sequence[int] | None = None
) -> list[Measured]:
    missed = missed or [0] * len(unwarranted)
    return [
        Measured(
            seed=seed,
            policy=policy,
            objectives=4,
            valid=True,
            missed_deadlines=m,
            switches=u + 1,
            unwarranted=u,
            switch_backs=0,
            missed_opportunities=0,
            credits=1.0,
            spare_mean=None,
            spare_min=None,
            flow_mean=None,
        )
        for seed, (u, m) in enumerate(zip(unwarranted, missed, strict=True))
    ]


# -------------------------------------------------------------------- bootstrap


def test_constant_differences_give_a_point_interval() -> None:
    assert bootstrap([-1.0] * 40) == (-1.0, -1.0)
    assert bootstrap([]) == (0.0, 0.0)


def test_balanced_differences_give_an_interval_around_zero() -> None:
    low, high = bootstrap([-1.0] * 50 + [1.0] * 50)
    assert low < 0 < high


def test_the_bootstrap_is_reproducible() -> None:
    differences = [float(i % 5 - 2) for i in range(60)]
    assert bootstrap(differences) == bootstrap(differences)


# ---------------------------------------------------------------------- paired


def test_paired_totals_and_mean_difference() -> None:
    made = {"a": runs("a", [3, 3, 3, 3]), "b": runs("b", [1, 2, 1, 2])}
    result = paired(made, "a", "b", "unwarranted")
    assert (result.total_a, result.total_b) == (12, 6)
    assert result.mean_difference == pytest.approx(-1.5)
    assert result.excludes_zero
    assert result.high < 0


def test_runs_must_pair_by_seed() -> None:
    made = {"a": runs("a", [1, 2]), "b": list(reversed(runs("b", [1, 2])))}
    with pytest.raises(AssertionError, match="pair by seed"):
        paired(made, "a", "b", "unwarranted")


# ----------------------------------------------------------------- regressions


def row(policy: str, *, valid: bool = True, expired: bool = False) -> HeldOut:
    verdict = "expired" if expired else "delivered"
    return HeldOut("ops (H)", "H1", policy, valid, 0, {"obj_feature": verdict})


def test_a_lost_valid_run_or_a_new_expiry_is_a_regression() -> None:
    rows = [row(AS_IT_IS), row("x", valid=False, expired=True)]
    found = regressions(rows, "x")
    assert any("valid under" in f for f in found)
    assert any("expired under x only" in f for f in found)


def test_matching_the_baseline_is_no_regression() -> None:
    assert regressions([row(AS_IT_IS, expired=True), row("x", expired=True)], "x") == []


# ------------------------------------------------------------------------- bar


def test_the_bar_holds_with_far_fewer_unwarranted_switches_and_no_more_misses() -> None:
    made = {
        INFORMED_DISCRETE: runs(INFORMED_DISCRETE, [2] * 30),
        INFORMED_GRADED: runs(INFORMED_GRADED, [1] * 30),
    }
    result = bar(made, [row(AS_IT_IS), row(INFORMED_GRADED)])
    assert result.fewer_by == pytest.approx(0.5)
    assert (result.fewer_enough, result.no_more_missed, result.holds) == (True, True, True)


def test_the_bar_fails_under_ten_percent_fewer() -> None:
    discrete = [10] * 30
    graded = [10] * 28 + [9, 9]  # 2 fewer of 300
    made = {
        INFORMED_DISCRETE: runs(INFORMED_DISCRETE, discrete),
        INFORMED_GRADED: runs(INFORMED_GRADED, graded),
    }
    result = bar(made, [])
    assert result.fewer_by < 0.10
    assert not result.holds


def test_the_bar_fails_with_more_missed_deadlines() -> None:
    made = {
        INFORMED_DISCRETE: runs(INFORMED_DISCRETE, [2] * 30, [0] * 30),
        INFORMED_GRADED: runs(INFORMED_GRADED, [1] * 30, [1] + [0] * 29),
    }
    result = bar(made, [])
    assert result.fewer_enough
    assert not result.no_more_missed
    assert not result.holds


def test_the_bar_fails_with_a_held_out_regression() -> None:
    made = {
        INFORMED_DISCRETE: runs(INFORMED_DISCRETE, [2] * 30),
        INFORMED_GRADED: runs(INFORMED_GRADED, [1] * 30),
    }
    result = bar(made, [row(AS_IT_IS), row(INFORMED_GRADED, valid=False)])
    assert result.regressions
    assert not result.holds


# ------------------------------------------------------------- real structure


def test_every_policy_runs_on_the_same_seeds_in_order() -> None:
    made = evaluate_stress([0, 1], GRADED_CELLS)
    assert set(made) == set(GRADED_CELLS)
    for measured in made.values():
        assert [m.seed for m in measured] == [0, 1]


def test_the_held_out_regression_covers_every_policy_and_scenario() -> None:
    rows = held_out(GRADED_POLICIES)
    assert len(rows) == 23 * len(GRADED_POLICIES)
    assert {r.workflow for r in rows} == {
        "ops (H)",
        "editorial (G)",
        "casework (C)",
        "research and support (R, S)",
    }
    assert regressions(rows, AS_IT_IS) == []  # nothing regresses against itself


# ---------------------------------------------------------------------- report


def test_the_report_states_the_bar_and_every_policy() -> None:
    from impetus.eval.graded import evaluate, render

    report = evaluate([0, 1], GRADED_POLICIES)
    text = render(report, title="Graded selection: results", command="impetus eval --graded")
    assert text.startswith("# Graded selection: results\n")
    assert "**Graded wins on these seeds**" in text
    for name in GRADED_POLICIES:
        assert f"| {name} |" in text
    assert render(report, title="t", command="c") == render(
        evaluate([0, 1], GRADED_POLICIES), title="t", command="c"
    )
