"""The built-in motives, through the registry, on snapshots from the worked example."""

import pytest

from impetus.core.budget import Usage
from impetus.core.records import OutcomeStatus
from impetus.motives.builtin.evidence_check import EvidenceCheck
from impetus.motives.builtin.resolve_blocker import ResolveBlocker
from impetus.motives.registry import MotiveRegistry
from tests.fixtures.research import (
    COMPARISON,
    observation,
    outcome,
    result,
    two_runs_finished,
)


@pytest.fixture
def registry() -> MotiveRegistry:
    return MotiveRegistry(
        [
            ResolveBlocker(estimated_cost=Usage(gpu_hours=0.5)),
            EvidenceCheck(attributes=frozenset({"eval_split"}), estimated_cost=Usage(gpu_hours=1)),
        ]
    )


def test_incompatible_splits_propose_a_correction(registry: MotiveRegistry) -> None:
    snap = two_runs_finished(split_b="split-2")
    event = outcome("run_b", OutcomeStatus.SUCCEEDED, result("B", "split-2"))
    round_ = registry.propose(event, snap)
    assert round_.failures == ()
    [correction] = round_.proposals
    assert correction.target_outcome == "reconcile eval_split across results"
    assert correction.evidence[0].refs == ("split-1", "split-2")
    assert {e.refs[0] for e in correction.evidence[1:]} == {"run-A", "run-B"}
    assert correction.unlocks == {COMPARISON}


def test_compatible_results_propose_nothing(registry: MotiveRegistry) -> None:
    snap = two_runs_finished(split_b="split-1")
    event = outcome("run_b", OutcomeStatus.SUCCEEDED, result("B", "split-1"))
    assert registry.propose(event, snap).proposals == ()


def test_queued_run_failing_proposes_unblocking(registry: MotiveRegistry) -> None:
    snap = two_runs_finished(split_b="split-1")
    [fix] = registry.propose(outcome("run_c", OutcomeStatus.FAILED), snap).proposals
    assert fix.target_outcome == "unblock run explainer c"
    assert fix.unlocks == {COMPARISON}


def test_failed_run_with_mismatched_split_raises_both(registry: MotiveRegistry) -> None:
    snap = two_runs_finished(split_b="split-1")
    event = outcome("run_c", OutcomeStatus.FAILED, result("C", "split-3"))
    outcomes = sorted(p.target_outcome for p in registry.propose(event, snap).proposals)
    assert outcomes == ["reconcile eval_split across results", "unblock run explainer c"]


def test_monitor_reporting_a_blocker(registry: MotiveRegistry) -> None:
    snap = two_runs_finished(split_b="split-1")
    event = observation("cluster queue is paused", blocks="run_c")
    [fix] = registry.propose(event, snap).proposals
    assert fix.target_outcome == "unblock run explainer c"
    assert fix.evidence[0].claim == "cluster queue is paused"


def test_observation_and_failure_merge_into_one_proposal(registry: MotiveRegistry) -> None:
    snap = two_runs_finished(split_b="split-1")
    from_failure = registry.propose(outcome("run_c", OutcomeStatus.FAILED), snap).proposals
    from_monitor = registry.propose(observation("queue paused", blocks="run_c"), snap).proposals
    assert from_failure[0].dedup_key == from_monitor[0].dedup_key
