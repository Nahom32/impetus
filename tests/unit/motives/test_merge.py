import pytest

from impetus.core.budget import Usage
from impetus.core.ids import ObjectiveId
from impetus.motives.merge import combine, merge
from tests.factories import evidence, proposal


def test_distinct_outcomes_stay_separate() -> None:
    a, b = proposal("validate runs"), proposal("search papers")
    assert merge([a, b]) == [a, b]


def test_same_outcome_under_different_objectives_stays_separate() -> None:
    a = proposal("validate runs")
    b = proposal("validate runs", objective_id=ObjectiveId("obj_other"))
    assert merge([a, b]) == [a, b]


def test_single_proposal_unchanged() -> None:
    a = proposal()
    assert merge([a]) == [a]
    assert combine([a]) is a


def test_same_outcome_merges_keeping_all_evidence() -> None:
    a = proposal(
        "Validate  finished runs",
        proposed_by="evidence_check",
        evidence=(evidence("splits differ"), evidence("shared")),
        expected_benefit="catch split mismatch",
        estimated_cost=Usage(gpu_hours=1, api_calls=5),
        unlocks=frozenset({"table"}),
    )
    b = proposal(
        "validate finished runs",
        proposed_by="resolve_blocker",
        evidence=(evidence("shared"), evidence("run C failed")),
        expected_benefit="unblock run C",
        estimated_cost=Usage(gpu_hours=2),
        unlocks=frozenset({"report"}),
        required_capability="other",
    )
    [merged] = merge([a, b])
    assert merged.target_outcome == "Validate  finished runs"
    assert merged.required_capability == a.required_capability
    assert merged.proposed_by == "evidence_check, resolve_blocker"
    assert merged.evidence == (
        evidence("splits differ"),
        evidence("shared"),
        evidence("run C failed"),
    )
    assert merged.expected_benefit == "catch split mismatch; unblock run C"
    assert merged.estimated_cost == Usage(gpu_hours=2, api_calls=5)
    assert merged.unlocks == {"table", "report"}


def test_merge_keeps_first_appearance_order() -> None:
    a1, b, a2 = proposal("a"), proposal("b"), proposal("a", proposed_by="other")
    assert [p.target_outcome for p in merge([a1, b, a2])] == ["a", "b"]


def test_same_motive_credited_once() -> None:
    [merged] = merge([proposal("a"), proposal("a", evidence=(evidence("more"),))])
    assert merged.proposed_by == "evidence_check"


def test_combine_refuses_different_outcomes() -> None:
    with pytest.raises(ValueError, match="same dedup key"):
        combine([proposal("a"), proposal("b")])
