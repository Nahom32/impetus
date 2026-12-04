"""The task-queue baseline: same configuration, simpler control."""

from dataclasses import replace
from datetime import timedelta
from pathlib import Path

from impetus.core.clock import ManualClock
from impetus.eval.baseline import QueueBaseline
from impetus.eval.cluster import Cluster
from impetus.eval.metrics import measure
from impetus.eval.scenario import START, Crash, Input
from impetus.eval.simulate import simulate
from impetus.eval.systems import ImpetusSystem
from impetus.events.sources.observation import Observation
from impetus.runtime.build import build_parts
from impetus.runtime.config import parse
from tests.integration.eval.test_impetus_runs import TWO, script


def test_it_gets_the_same_skills_motives_and_checks_as_impetus(tmp_path: Path) -> None:
    config = parse(TWO.config)
    clock = ManualClock(START)
    baseline = QueueBaseline(config, clock, Cluster(clock, script), tmp_path / "q.db")
    parts = build_parts(config)
    assert sorted(m.name for m in baseline._parts.motives) == sorted(m.name for m in parts.motives)
    assert [c.name for c in baseline._parts.capabilities.available()] == [
        c.name for c in parts.capabilities.available()
    ]
    assert baseline._objective.budget.limit == config.objectives[0].budget
    domain = baseline._parts.domain
    assert domain is not None
    assert domain.delivery is not None  # the same completion criteria decide validity


def test_runs_tasks_one_at_a_time_in_arrival_order() -> None:
    run = simulate(TWO, QueueBaseline)
    m = measure(run)
    assert (m.system, m.delivery, m.valid) == ("task queue", "delivered", True)
    assert [(e.outcome, e.started_at - START) for e in run.executions] == [
        ("run explainer A", timedelta(0)),
        ("run explainer B", timedelta(minutes=60)),
        ("recheck the comparison", timedelta(minutes=120)),
    ]
    assert m.makespan > measure(simulate(TWO, ImpetusSystem)).makespan


def test_anything_proposed_is_queued_even_out_of_scope() -> None:
    found = Input(
        timedelta(minutes=10),
        lambda now: Observation(
            source="paper_search",
            claim="explainer D",
            observed_at=now,
            data={"explainer": "D"},
            objective_id="obj",  # type: ignore[arg-type]
        ),
    )
    run = simulate(replace(TWO, inputs=(*TWO.inputs, found)), QueueBaseline)
    assert "add explainer D to the comparison" in [e.outcome for e in run.executions]
    impetus = simulate(replace(TWO, inputs=(*TWO.inputs, found)), ImpetusSystem)
    assert "add explainer D to the comparison" not in [e.outcome for e in impetus.executions]


def test_a_crash_reruns_what_was_running() -> None:
    run = simulate(
        replace(TWO, crashes=(Crash(timedelta(minutes=20), timedelta(minutes=5)),)), QueueBaseline
    )
    m = measure(run)
    assert m.duplicates_after_restart == 1
    assert [e.outcome for e in run.executions].count("run explainer A") == 2
    assert m.time_to_resume == (timedelta(minutes=60),)  # the rerun starts from scratch at 25


def test_it_stops_starting_work_once_spending_reaches_the_limit() -> None:
    tight = {
        **TWO.config,
        "objectives": [{**TWO.config["objectives"][0], "budget": {"gpu_hours": 2}}],
    }
    run = simulate(replace(TWO, config=tight), QueueBaseline)
    m = measure(run)
    assert [e.outcome for e in run.executions] == ["run explainer A"]  # 3 of 2 spent, then stops
    assert m.over_budget == {"gpu_hours": 1}
    assert not m.valid
