"""The third workflow is built as specified, and the casework pack works.

No goal-selection policy is run on C1 to C5 here: that is the test. These
check the scenarios against ``docs/lookahead-third-workflow.md`` and run the
pack on development scenarios with one objective each.
"""

from dataclasses import replace
from datetime import timedelta

from impetus.eval.scenario import START
from impetus.eval.simulate import simulate
from impetus.eval.systems import ImpetusSystem
from impetus.eval.third import C1, C2, C3, C4, C5, FILING, THIRD, WORK, _request
from impetus.runtime.build import build_parts
from impetus.runtime.config import parse


def test_the_outcome_names_are_the_packs() -> None:
    from impetus.domains.casework.settings import Settings

    costs = Settings().costs
    assert set(WORK) == set(costs)
    for name, (latency, credits) in WORK.items():
        assert (costs[name]["minutes"], costs[name]["credits"]) == (
            latency.total_seconds() / 60,
            credits,
        )


def _hm(h: int, m: int = 0) -> timedelta:
    return timedelta(hours=h, minutes=m)


def test_five_scenarios_as_specified() -> None:
    assert [c.scenario.name.split(":")[0] for c in THIRD] == ["C1", "C2", "C3", "C4", "C5"]
    for case in THIRD:
        config = parse(case.scenario.config)
        assert build_parts(config).domain is not None
        assert all(o.priority == 1 for o in config.objectives)
        assert config.objectives[0].id == FILING

    def terms(case: object) -> list[tuple[str, timedelta]]:
        config = parse(case.scenario.config)  # type: ignore[attr-defined]
        return [(o.outcome, o.deadline - START) for o in config.objectives]  # type: ignore[operator]

    assert terms(C1) == [
        ("deliver the filing", _hm(10)),
        ("deliver the motion", _hm(3, 30)),
        ("deliver the motion", _hm(3, 40)),
    ]
    assert terms(C2) == [("deliver the filing", _hm(7, 15)), ("deliver the letter", _hm(1, 55))]
    assert terms(C3)[1] == ("deliver the motion", _hm(6))
    assert terms(C4)[1] == ("deliver the motion", _hm(3))
    assert terms(C5)[1] == ("deliver the motion", _hm(4, 30))
    assert all(i.at == _hm(1) for c in THIRD for i in c.scenario.inputs[1:])
    assert [c.latest_start for c in THIRD] == [_hm(1, 10), _hm(1, 25), None, _hm(1), _hm(2, 45)]


# ------------------------------------------------- development scenarios


def _alone(kind: str, oid: str) -> object:
    from impetus.core.ids import ObjectiveId

    base = C2 if kind == "letter" else C3
    config = dict(base.scenario.config)
    config["objectives"] = [o for o in config["objectives"] if o["id"] == oid]
    return replace(
        base.scenario,
        name=f"dev: {kind} alone",
        config=config,
        inputs=(_request(timedelta(0), ObjectiveId(oid), kind),),
    )


def test_development_a_filing_alone_takes_six_and_a_quarter_hours() -> None:
    run = simulate(_alone("filing", FILING), ImpetusSystem)  # type: ignore[arg-type]
    assert run.deliveries[FILING].at == START + _hm(6, 15)


def test_development_a_motion_alone_takes_an_hour_and_three_quarters() -> None:
    run = simulate(_alone("motion", "obj_motion"), ImpetusSystem)  # type: ignore[arg-type]
    [delivery] = run.deliveries.values()
    assert delivery.at == START + _hm(1, 45)
    assert [e.outcome for e in run.executions] == [
        "draft the motion",
        "have the motion reviewed",
        "file the motion",
    ]


def test_development_a_letter_alone_is_one_step() -> None:
    run = simulate(_alone("letter", "obj_letter"), ImpetusSystem)  # type: ignore[arg-type]
    [delivery] = run.deliveries.values()
    assert delivery.at == START + _hm(0, 30)


# ----------------------------------------------- regressions found by Run 1


def test_an_objective_is_not_drained_before_its_next_step_is_proposed() -> None:
    """Run 1, defect 2: in C1 motion A's review and motion B's draft finish at
    2:30 together. The deadline scheduler, which delivers once an objective's
    work is drained, must not deliver motion B before its review is proposed."""
    from impetus.core.ids import ObjectiveId
    from impetus.eval.metrics import measure
    from impetus.eval.policies import DEADLINE_SCHEDULER
    from impetus.eval.systems import on_shared_executor

    run = simulate(C1.scenario, on_shared_executor("scheduler", DEADLINE_SCHEDULER))
    outcomes = [e.outcome for e in run.executions if run.owners.get(e.goal_id) == "obj_motion_b"]
    assert outcomes == ["draft the motion", "have the motion reviewed", "file the motion"]
    assert measure(run).objectives[ObjectiveId("obj_motion_b")] == ("delivered", True)


def test_a_switch_never_pauses_work_that_has_just_finished() -> None:
    """Run 1, defect 3: in C1 the filing's research ends at 3:00 as motion A's
    deadline-near timer fires. Strict switching must not suspend the finished
    research, so the filing's draft is still proposed and done."""
    from impetus.eval.policies import STRICT_SWITCHING
    from impetus.eval.systems import on_shared_executor

    run = simulate(C1.scenario, on_shared_executor("strict", STRICT_SWITCHING))
    filing = [e.outcome for e in run.executions if run.owners.get(e.goal_id) == FILING]
    assert filing[:2] == ["research the filing", "draft the filing"]
    assert not any(
        e.attempt_id in run.stopped for e in run.executions if e.outcome == "research the filing"
    )


def test_a_deferred_delivery_keeps_the_proposals_of_the_event_that_deferred_it() -> None:
    """In G1 the brief's draft and the report's edit finish at 5:00 together.
    FIFO's first decision would deliver the report before its own report
    proposes finalising it, so that delivery waits for the next event; the
    brief's edit, proposed by the first event, must not be lost meanwhile."""
    from impetus.core.ids import ObjectiveId
    from impetus.eval.fresh import G1
    from impetus.eval.metrics import measure
    from impetus.eval.policies import FIFO
    from impetus.eval.systems import on_shared_executor

    run = simulate(G1.scenario, on_shared_executor("fifo", FIFO))
    brief = [e.outcome for e in run.executions if run.owners.get(e.goal_id) == "obj_second"]
    assert brief == ["draft the brief", "edit the brief", "finalise the brief"]
    verdicts = measure(run).objectives
    assert verdicts[ObjectiveId("obj_second")] == ("delivered", True)
    assert verdicts[ObjectiveId("obj_report")] == ("delivered", True)
