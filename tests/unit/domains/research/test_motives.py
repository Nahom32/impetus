from impetus.core.budget import Usage
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.records import OutcomeStatus
from impetus.domains.research.motives import (
    ComparisonProgress,
    CorrectiveRerun,
    ExplainerDiscovery,
    PlanComparison,
    results,
)
from impetus.domains.research.settings import COMPARISON, RECHECK, VALIDATE, Settings
from tests.factories import OBJ, goal
from tests.unit.domains.research.helpers import (
    SETTINGS,
    finished,
    observed,
    requested,
    result,
    run,
    state,
)

A1, B2, C1 = result("A", "split-1"), result("B", "split-2"), result("C", "split-1", minutes=5)


# ----------------------------------------------------------------- planning


def test_a_request_plans_a_run_per_requested_explainer() -> None:
    proposals = PlanComparison(SETTINGS).propose(requested(), state())
    assert [p.target_outcome for p in proposals] == [
        "run explainer A",
        "run explainer B",
        "run explainer C",
    ]
    first = proposals[0]
    assert first.required_capability == "run_explainer"
    assert first.estimated_cost == Usage(gpu_hours=3, minutes=60)
    assert first.unlocks == {COMPARISON}
    assert first.evidence[0].claim == "compare explainers A, B and C"


def test_runs_already_planned_are_not_proposed_again() -> None:
    proposals = PlanComparison(SETTINGS).propose(requested(), state(run("A", GoalState.READY)))
    assert [p.target_outcome for p in proposals] == ["run explainer B", "run explainer C"]


def test_a_run_that_failed_is_not_proposed_again() -> None:
    failed = run("A", GoalState.CLOSED, closure_reason=ClosureReason.FAILED)
    proposals = PlanComparison(SETTINGS).propose(requested(), state(failed))
    assert [p.target_outcome for p in proposals] == ["run explainer B", "run explainer C"]
    found = observed("explainer A looks promising", explainer="A")
    assert ExplainerDiscovery(SETTINGS).propose(found, state(failed)) == []


def test_a_run_closed_for_another_reason_can_be_proposed_again() -> None:
    cancelled = run("A", GoalState.CLOSED, closure_reason=ClosureReason.CANCELLED)
    proposals = PlanComparison(SETTINGS).propose(requested(), state(cancelled))
    assert [p.target_outcome for p in proposals] == [
        "run explainer A",
        "run explainer B",
        "run explainer C",
    ]


# ----------------------------------------------------------------- progress


def test_validate_while_the_third_run_is_queued() -> None:
    snap = state(
        run("A", GoalState.SATISFIED, A1),
        run("B", GoalState.SATISFIED, B2),
        run("C", GoalState.BLOCKED),
    )
    [validate] = ComparisonProgress(SETTINGS).propose(finished("run_B", B2), snap)
    assert validate.target_outcome == VALIDATE
    assert validate.required_capability == "validate"
    assert validate.expected_benefit == "catch problems while C still runs"
    assert validate.evidence == (A1, B2)


def test_one_finished_run_is_not_enough_to_validate() -> None:
    snap = state(
        run("A", GoalState.SATISFIED, A1), run("B", GoalState.BLOCKED), run("C", GoalState.BLOCKED)
    )
    assert ComparisonProgress(SETTINGS).propose(finished("run_A", A1), snap) == []


def test_the_last_run_prompts_a_recheck_with_every_result() -> None:
    snap = state(
        run("A", GoalState.SATISFIED, A1),
        run("B", GoalState.SATISFIED, B2),
        run("C", GoalState.SATISFIED, C1),
    )
    [recheck] = ComparisonProgress(SETTINGS).propose(finished("run_C", C1), snap)
    assert recheck.target_outcome == RECHECK
    assert recheck.evidence == (A1, B2, C1)


def test_other_outcomes_change_nothing() -> None:
    validation = goal("v", GoalState.SATISFIED, target_outcome=VALIDATE)
    snap = state(run("A", GoalState.SATISFIED, A1), validation)
    motive = ComparisonProgress(SETTINGS)
    assert motive.propose(finished("v"), snap) == []
    assert motive.propose(finished("run_A", status=OutcomeStatus.FAILED), snap) == []
    assert motive.propose(finished("ghost"), snap) == []


def test_a_rerun_replaces_the_result_it_redoes() -> None:
    rerun = goal(
        "rerun_B",
        GoalState.SATISFIED,
        target_outcome="rerun explainer B on split-1",
        evidence=(result("B", "split-1", minutes=30),),
    )
    snap = state(run("A", GoalState.SATISFIED, A1), run("B", GoalState.SATISFIED, B2), rerun)
    assert {n: e.data["eval_split"] for n, e in results(snap, OBJ, SETTINGS).items()} == {
        "A": "split-1",
        "B": "split-1",
    }


# ---------------------------------------------------------------- discovery


def test_a_new_explainer_is_proposed_as_an_extension_that_needs_approval() -> None:
    [extend] = ExplainerDiscovery(SETTINGS).propose(
        observed("found explainer D in a 2026 survey", explainer="D"), state()
    )
    assert extend.target_outcome == "add explainer D to the comparison"
    assert extend.required_capability == "extend_comparison"
    assert extend.unlocks == frozenset()


def test_a_requested_explainer_without_a_run_is_planned() -> None:
    [planned] = ExplainerDiscovery(SETTINGS).propose(
        observed("C is available", explainer="C"), state()
    )
    assert planned.target_outcome == "run explainer C"
    assert (
        ExplainerDiscovery(SETTINGS).propose(
            observed("C is available", explainer="C"), state(run("C", GoalState.READY))
        )
        == []
    )
    assert ExplainerDiscovery(SETTINGS).propose(observed("nothing found"), state()) == []


# -------------------------------------------------------------- correction


def test_a_check_that_finds_a_bad_split_proposes_a_rerun() -> None:
    verdict = result("B", "split-1", rerun="B")
    reconcile = goal(
        "reconcile",
        GoalState.SATISFIED,
        target_outcome="reconcile eval_split across results",
        evidence=(verdict,),
    )
    [rerun] = CorrectiveRerun(SETTINGS).propose(finished("reconcile", verdict), state(reconcile))
    assert rerun.target_outcome == "rerun explainer B on split-1"
    assert rerun.required_capability == "rerun_explainer"
    assert rerun.estimated_cost == Usage(gpu_hours=3, minutes=60)
    assert rerun.evidence == (verdict,)


def test_an_outstanding_rerun_is_raised_again_on_later_outcomes() -> None:
    verdict = result("B", "split-1", rerun="B")
    reconcile = goal("reconcile", GoalState.SATISFIED, evidence=(verdict,))
    snap = state(reconcile, run("C", GoalState.SATISFIED, C1))
    [again] = CorrectiveRerun(SETTINGS).propose(finished("run_C", C1), snap)
    assert again.target_outcome == "rerun explainer B on split-1"

    planned = goal("rerun_B", GoalState.READY, target_outcome="rerun explainer B on split-1")
    assert CorrectiveRerun(SETTINGS).propose(finished("run_C", C1), state(reconcile, planned)) == []
    assert (
        CorrectiveRerun(SETTINGS).propose(finished("run_C", status=OutcomeStatus.PROGRESS), snap)
        == []
    )
    assert CorrectiveRerun(SETTINGS).propose(finished("ghost"), snap) == []


def test_a_rerun_that_failed_is_not_raised_again() -> None:
    verdict = result("B", "split-1", rerun="B")
    reconcile = goal("reconcile", GoalState.SATISFIED, evidence=(verdict,))
    failed = goal(
        "rerun_B",
        GoalState.CLOSED,
        target_outcome="rerun explainer B on split-1",
        closure_reason=ClosureReason.FAILED,
    )
    snap = state(reconcile, failed, run("C", GoalState.SATISFIED, C1))
    assert CorrectiveRerun(SETTINGS).propose(finished("run_C", C1), snap) == []


def test_an_explainer_read_from_free_text_is_proposed_too() -> None:
    from impetus.core.ids import EventId
    from impetus.core.records import Event, EventKind, Provenance
    from tests.factories import NOW

    interpreted = Event(
        id=EventId("evt_read"),
        kind=EventKind.OBSERVATION,
        occurred_at=NOW,
        provenance=Provenance(source="interpreter:model", received_at=NOW),
        objective_id=OBJ,
        payload={
            "claim": "a survey benchmarks PGExplainer",
            "refs": [],
            "data": {
                "findings": [
                    {
                        "claim": "new explainer",
                        "data": {"explainer": "PGExplainer"},
                        "confidence": 0.9,
                    }
                ]
            },
        },
    )
    [extend] = ExplainerDiscovery(SETTINGS).propose(interpreted, state())
    assert extend.target_outcome == "add explainer PGExplainer to the comparison"


def test_an_objective_with_its_own_comparison_plans_and_checks_its_explainers() -> None:
    own = Settings.parse({"comparisons": {str(OBJ): ["D", "E"]}})
    proposals = PlanComparison(own).propose(requested(), state())
    assert [p.target_outcome for p in proposals] == ["run explainer D", "run explainer E"]
    d, e = result("D", "split-1"), result("E", "split-1", minutes=5)
    snap = state(run("D", GoalState.SATISFIED, d), run("E", GoalState.SATISFIED, e))
    last = finished("run_E", e)
    assert [p.target_outcome for p in ComparisonProgress(own).propose(last, snap)] == [RECHECK]
