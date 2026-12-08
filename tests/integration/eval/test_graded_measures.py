"""Measures of the graded-selection comparison (``eval.graded``).

Hand-built cases check the judgement of switches against actual durations;
real runs only check that the measures are consistent and deterministic. How
the policies compare is the experiment's to say, not these tests'.
"""

from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from impetus.arbiter.selection import Selection
from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import AttemptId, DecisionId, EventId, GoalId, ObjectiveId
from impetus.core.lifecycle import GoalState
from impetus.core.records import Decision, DecisionAction
from impetus.core.snapshot import Snapshot
from impetus.eval.cluster import Environment, Execution
from impetus.eval.graded import Truth, judge, missed_opportunities, run_one, timelines
from impetus.eval.policies import AS_RUN
from impetus.eval.principles import Switched
from impetus.eval.scenario import START
from impetus.eval.simulate import Run
from impetus.eval.stress import Generated, Piece, generate
from impetus.eval.systems import Activity, Delivery
from impetus.runtime.config import Config
from tests.factories import goal, objective

HOUR = timedelta(hours=1)
X, Y = ObjectiveId("obj_0_brief"), ObjectiveId("obj_1_answer")
DRAFT = GoalId("goal_draft")


def world(*, y_due: timedelta, y_priority: int = 1) -> Generated:
    """The brief (X) drafting since 0:00, its draft taking 2 h in fact; an answer
    (Y) arriving at 1:00, taking 1 h in fact, due at ``y_due``."""
    base = generate(0)  # the editorial pack
    pieces = (
        Piece(X, "brief", timedelta(0), 10 * HOUR, 1, 1.7),
        Piece(Y, "answer", HOUR, y_due, y_priority, 1.0),
    )
    actual = dict(base.actual) | {"draft the brief": 2 * HOUR, "write the answer": HOUR}
    return replace(base, pieces=pieces, actual=actual)


def run_of(generated: Generated, *, stopped: dict[AttemptId, timedelta] | None = None) -> Run:
    draft = Execution(AttemptId("goal_draft/attempt-1"), DRAFT, "draft the brief", START, Usage())
    return Run(
        scenario=generated.scenario,
        system="test",
        delivery=Delivery("none"),
        executions=(draft,),
        activity=Activity(),
        restarts=(),
        limit={},
        finished_at=START,
        wall_seconds=0.0,
        owners={DRAFT: X},
        stopped={a: START + t for a, t in (stopped or {}).items()},
    )


def at_one(generated: Generated, action: DecisionAction) -> tuple[Decision, Snapshot]:
    drafting = goal(
        "goal_draft", GoalState.ACTIVE, objective_id=X, target_outcome="draft the brief"
    )
    seen = Snapshot(
        taken_at=START + HOUR,
        objectives=(objective(id=X), objective(id=Y, priority=generated.pieces[1].priority)),
        goals=(drafting,),
    )
    decision = Decision(
        id=DecisionId("dec_1"),
        trigger=EventId("evt_1"),
        action=action,
        rationale="test",
        decided_at=START + HOUR,
        budgets={},
        goal_id=GoalId("goal_answer") if action is DecisionAction.DISPATCH else DRAFT,
        objective_id=Y if action is DecisionAction.DISPATCH else X,
    )
    return decision, seen


def switch_at_one(generated: Generated) -> Switched:
    decision, seen = at_one(generated, DecisionAction.DISPATCH)
    return Switched(0, DRAFT, GoalId("goal_answer"), decision, seen)


# -------------------------------------------------------------------- timelines


def test_an_attempt_that_runs_to_the_end_takes_its_actual_duration() -> None:
    generated = world(y_due=4 * HOUR)
    [span] = timelines(run_of(generated), generated.actual, timedelta(minutes=15))
    assert (span.start, span.due, span.end, span.finished) == (
        START,
        START + 2 * HOUR,
        START + 2 * HOUR,
        True,
    )


def test_a_resumed_attempt_does_the_rest_plus_the_re_ramp() -> None:
    generated = world(y_due=4 * HOUR)
    first = Execution(AttemptId("goal_draft/attempt-1"), DRAFT, "draft the brief", START, Usage())
    again = Execution(
        AttemptId("goal_draft/attempt-2"), DRAFT, "draft the brief", START + 2 * HOUR, Usage()
    )
    run = replace(
        run_of(generated, stopped={AttemptId("goal_draft/attempt-1"): HOUR}),
        executions=(first, again),
    )
    stopped, resumed = timelines(run, generated.actual, timedelta(minutes=15))
    assert (stopped.end, stopped.finished) == (START + HOUR, False)
    assert resumed.done_before == pytest.approx(0.5)
    assert resumed.due == START + 2 * HOUR + timedelta(minutes=15) + HOUR


# ----------------------------------------------------------------- the verdict


def test_a_switch_is_warranted_when_waiting_would_miss_the_deadline() -> None:
    # waiting: 1:00 + 1 h left of the draft + 1 h of answer = 3:00 > 2:30
    generated = world(y_due=timedelta(hours=2, minutes=30))
    verdict = judge(Truth.of(generated, run_of(generated)), switch_at_one(generated))
    assert verdict.warranted
    assert "late" in verdict.why


def test_a_switch_is_unwarranted_when_waiting_would_still_meet_the_deadline() -> None:
    # waiting finishes at 3:00, before 3:30
    generated = world(y_due=timedelta(hours=3, minutes=30))
    verdict = judge(Truth.of(generated, run_of(generated)), switch_at_one(generated))
    assert not verdict.warranted
    assert "early" in verdict.why


def test_a_higher_priority_always_warrants_a_switch() -> None:
    generated = world(y_due=10 * HOUR, y_priority=2)
    verdict = judge(Truth.of(generated, run_of(generated)), switch_at_one(generated))
    assert (verdict.warranted, verdict.why) == (True, "higher priority")


def test_the_verdict_uses_actual_durations_not_estimates() -> None:
    # the brief's draft is estimated at 1 h; it takes 2 h in fact, which makes
    # waiting miss a 2:30 deadline that the estimate would have met
    generated = world(y_due=timedelta(hours=2, minutes=30))
    truth = Truth.of(generated, run_of(generated))
    assert truth.step_left(DRAFT, "draft the brief", START + HOUR) == HOUR
    assert truth.work_left(Y, START + HOUR) == HOUR


# -------------------------------------------------------- missed opportunities


def test_keeping_the_active_goal_when_a_switch_would_save_a_deadline_is_counted() -> None:
    generated = world(y_due=timedelta(hours=2, minutes=30))  # saved only by switching
    seen = [at_one(generated, DecisionAction.CONTINUE)]
    assert missed_opportunities(Truth.of(generated, run_of(generated)), seen) == {Y}


@pytest.mark.parametrize("due", [timedelta(hours=3, minutes=30), timedelta(hours=1, minutes=30)])
def test_no_opportunity_when_waiting_is_fine_or_nothing_could_save_it(due: timedelta) -> None:
    # 3:30: waiting is fine; 1:30: even starting at 1:00 finishes at 2:00, too late
    generated = world(y_due=due)
    seen = [at_one(generated, DecisionAction.CONTINUE)]
    assert missed_opportunities(Truth.of(generated, run_of(generated)), seen) == set()


# ------------------------------------------------------------------- real runs


@pytest.mark.parametrize("seed", [0, 1, 2, 3])
def test_the_measures_of_a_real_run_are_consistent(seed: int) -> None:
    measured = run_one(generate(seed), "impetus", AS_RUN)
    assert measured.objectives == len(generate(seed).pieces)
    assert 0 <= measured.unwarranted <= measured.switches
    assert 0 <= measured.missed_deadlines <= measured.objectives
    assert measured.switch_backs >= 0
    assert measured.missed_opportunities <= measured.objectives
    assert len(measured.judged) == measured.switches
    assert all(j.why for j in measured.judged)
    if measured.missed_deadlines < measured.objectives:
        assert measured.flow_mean is not None
        assert measured.spare_min is not None
        assert measured.spare_min >= 0


def test_a_run_is_measured_the_same_every_time() -> None:
    assert run_one(generate(5), "impetus", AS_RUN) == run_one(generate(5), "impetus", AS_RUN)


def test_reconstructed_ends_are_when_the_cluster_reported_them() -> None:
    from impetus.eval.graded import Observed
    from impetus.eval.policies import GRADED_POLICIES
    from impetus.eval.simulate import simulate

    checked = 0
    for seed in range(12):
        generated = generate(seed)
        for selection in GRADED_POLICIES.values():

            def factory(
                config: Config,
                clock: ManualClock,
                cluster: Environment,
                path: Path,
                selection: Selection = selection,
            ) -> Observed:
                return Observed(config, clock, cluster, path, selection=selection, name="x")

            run = simulate(generated.scenario, factory)
            reported = {attempt: at for at, attempt in run.activity.applied}
            for span in timelines(run, generated.actual, generated.scenario.resume_latency):
                if span.finished:
                    assert reported[span.attempt] == span.end, (seed, span.outcome)
                    checked += 1
    assert checked > 500
