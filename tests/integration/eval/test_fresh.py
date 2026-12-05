"""The fresh workflow is built as specified, and the editorial pack works.

No goal-selection policy is run on G1 to G5 here: that is the test. These
check the scenarios against ``docs/strict-switching-confirmation.md`` and run
the pack on development scenarios with one objective each, where there is
nothing to arbitrate.
"""

from dataclasses import replace
from datetime import timedelta

from impetus.eval.fresh import (
    FRESH,
    G1,
    G2,
    G3,
    G4,
    G5,
    REPORT,
    SECOND,
    WORK,
    _request,
)
from impetus.eval.metrics import measure
from impetus.eval.scenario import START
from impetus.eval.simulate import simulate
from impetus.eval.systems import ImpetusSystem
from impetus.runtime.build import build_parts
from impetus.runtime.config import parse


def test_the_outcome_names_are_the_packs() -> None:
    from impetus.domains.editorial.settings import Settings

    assert set(WORK) == set(Settings().costs)
    for outcome, (latency, credits) in WORK.items():
        cost = Settings().costs[outcome]
        assert (cost["minutes"], cost["credits"]) == (latency.total_seconds() / 60, credits)


def test_five_scenarios_with_two_objectives_of_equal_priority() -> None:
    assert [c.scenario.name.split(":")[0] for c in FRESH] == ["G1", "G2", "G3", "G4", "G5"]
    for case in FRESH:
        config = parse(case.scenario.config)
        assert build_parts(config).domain is not None
        report, second = config.objectives
        assert (report.id, second.id) == (REPORT, SECOND)
        assert report.priority == second.priority == 1
        assert report.deadline == START + timedelta(hours=10)


def test_the_requests_and_deadlines_are_as_specified() -> None:
    def terms(case: object) -> tuple[timedelta, timedelta, str]:
        scenario = case.scenario  # type: ignore[attr-defined]
        second = parse(scenario.config).objectives[1]
        assert second.deadline is not None
        return scenario.inputs[1].at, second.deadline - START, second.outcome

    hour = timedelta(hours=1)
    assert terms(G1) == (hour, timedelta(hours=6, minutes=30), "deliver the brief")
    assert terms(G2) == (hour, timedelta(hours=3), "deliver the brief")
    assert terms(G3) == (timedelta(hours=3, minutes=30), timedelta(hours=6), "deliver the brief")
    assert terms(G4) == (hour, timedelta(hours=5), "deliver the brief")
    assert terms(G5) == (hour, timedelta(hours=2, minutes=30), "deliver the answer")
    assert [c.warranted for c in FRESH] == [False, True, False, True, True]
    assert [c.latest_start for c in (G2, G4, G5)] == [
        timedelta(hours=1, minutes=15),
        timedelta(hours=3, minutes=15),
        timedelta(hours=1, minutes=30),
    ]


# ------------------------------------------------- development scenarios


def test_development_a_report_alone_is_drafted_edited_and_finalised() -> None:
    alone = replace(G1.scenario, name="dev: report alone", inputs=G1.scenario.inputs[:1])
    run = simulate(alone, ImpetusSystem)
    assert run.deliveries[REPORT].kind == "delivered"
    assert run.deliveries[REPORT].at == START + timedelta(hours=5, minutes=30)
    assert [e.outcome for e in run.executions] == [
        "draft the report",
        "edit the report",
        "finalise the report",
    ]
    assert measure(run).objectives[REPORT] == ("delivered", True)


def test_development_a_brief_alone_takes_an_hour_and_three_quarters() -> None:
    alone = replace(
        G1.scenario, name="dev: brief alone", inputs=(_request(timedelta(0), SECOND, "brief"),)
    )
    run = simulate(alone, ImpetusSystem)
    assert run.deliveries[SECOND].at == START + timedelta(hours=1, minutes=45)


def test_development_an_answer_alone_is_one_step() -> None:
    alone = replace(
        G5.scenario, name="dev: answer alone", inputs=(_request(timedelta(0), SECOND, "answer"),)
    )
    run = simulate(alone, ImpetusSystem)
    assert run.deliveries[SECOND].at == START + timedelta(hours=1)
    assert [e.outcome for e in run.executions] == ["write the answer"]
