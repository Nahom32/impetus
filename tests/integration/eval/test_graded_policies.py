"""The policies of the graded-selection comparison (``docs/graded-selection.md``).

Their composition is checked here, and that each runs through the real
simulation; how they compare is the experiment's to say, not these tests'.
"""

from impetus.arbiter.graded import DiscreteInformed, GradedScorer, GradedSwitching, Guarded
from impetus.arbiter.ranking import RuleRanker, ScoreRanker
from impetus.arbiter.selection import ContextualSwitching
from impetus.arbiter.switching import SwitchingPolicy
from impetus.eval.metrics import measure
from impetus.eval.policies import (
    AS_RUN,
    GRADED_CELLS,
    GRADED_POLICIES,
    GRADED_REFERENCES,
    POLICIES,
    systems,
)
from impetus.eval.scenarios import SINGLE
from impetus.eval.simulate import simulate


def test_four_cells_cross_form_with_information() -> None:
    assert list(GRADED_CELLS) == [
        "discrete, current inputs",
        "discrete, informed",
        "graded, current inputs",
        "graded, informed",
    ]
    discrete, informed, graded, full = GRADED_CELLS.values()
    assert isinstance(discrete.ranker, RuleRanker)
    assert isinstance(informed.ranker, RuleRanker)
    assert isinstance(graded.ranker, ScoreRanker)
    assert isinstance(full.ranker, ScoreRanker)
    assert isinstance(discrete.switching, Guarded)
    assert isinstance(discrete.switching.inner, SwitchingPolicy)
    assert discrete.switching.inner.slack_alone_interrupts
    assert isinstance(informed.switching, DiscreteInformed)
    assert graded.switching == discrete.switching
    assert isinstance(full.switching, GradedSwitching)


def test_every_cell_has_the_guard_and_no_lookahead() -> None:
    for name, cell in GRADED_CELLS.items():
        assert not cell.lookahead, name
        assert isinstance(cell.switching, ContextualSwitching), name


def test_the_references_include_impetus_as_it_is() -> None:
    assert GRADED_REFERENCES["impetus as it is"] is AS_RUN
    assert set(GRADED_POLICIES) == set(GRADED_CELLS) | set(GRADED_REFERENCES)


def test_the_existing_experiments_are_untouched() -> None:
    assert set(POLICIES) == {"impetus", "fifo", "deadline scheduler"}
    assert not set(GRADED_POLICIES) & set(POLICIES)


def test_every_policy_runs_through_the_simulation() -> None:
    made = systems(GRADED_POLICIES)
    for name in GRADED_POLICIES:
        metrics = measure(simulate(SINGLE, made[name]))
        assert metrics.valid, name


def test_the_graded_scorer_is_the_declared_one() -> None:
    full = GRADED_CELLS["graded, informed"]
    assert isinstance(full.ranker, ScoreRanker)
    assert isinstance(full.switching, GradedSwitching)
    assert full.switching.params == GradedScorer().params
