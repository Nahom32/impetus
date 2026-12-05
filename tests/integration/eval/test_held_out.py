"""The held-out scenarios are built as specified, and the ops pack works.

No goal-selection policy is run on H1 to H5 here: that is the experiment.
These tests check that the scenarios match ``docs/goal-selection-experiment.md``,
and run the pack on two development scenarios that are not part of it, each
with one objective and so nothing to arbitrate: the feature alone, and an
incident alone.
"""

from dataclasses import replace
from datetime import timedelta

from impetus.core.budget import Usage
from impetus.domains.ops.settings import (
    DEPLOY,
    IMPLEMENT,
    MITIGATE,
    REVIEW,
    ROOT_CAUSE,
    TESTS,
    TRIAGE,
    VERIFY,
)
from impetus.eval.held_out import (
    FEATURE,
    H1,
    H2,
    H3,
    H4,
    H5,
    HELD_OUT,
    INCIDENT,
    alert,
    ship_request,
)
from impetus.eval.metrics import measure
from impetus.eval.scenario import START
from impetus.eval.simulate import simulate
from impetus.eval.systems import ImpetusSystem
from impetus.runtime.build import build_parts
from impetus.runtime.config import parse


def test_the_outcome_names_are_the_packs() -> None:
    from impetus.domains.ops import settings as pack
    from impetus.eval import held_out

    for name in (
        "IMPLEMENT",
        "TESTS",
        "REVIEW",
        "DEPLOY",
        "TRIAGE",
        "MITIGATE",
        "VERIFY",
        "ROOT_CAUSE",
    ):
        assert getattr(held_out, name) == getattr(pack, name), name


def test_five_scenarios_on_the_ops_pack() -> None:
    assert [s.name.split(":")[0] for s in HELD_OUT] == ["H1", "H2", "H3", "H4", "H5"]
    for scenario in HELD_OUT:
        config = parse(scenario.config)
        assert build_parts(config).domain is not None
        assert [o.id for o in config.objectives] == [FEATURE, INCIDENT]
        feature, incident = config.objectives
        assert (feature.priority, feature.deadline, feature.budget) == (
            1,
            START + timedelta(hours=10),
            Usage(credits=6),
        )
        assert incident.budget == Usage(credits=4)
        assert (scenario.resume_latency, scenario.resume_usage) == (
            timedelta(minutes=15),
            Usage(credits=0.1),
        )
        assert scenario.necessary == {IMPLEMENT, TESTS, REVIEW, DEPLOY, TRIAGE, MITIGATE, VERIFY}


def test_severity_sets_the_incident_terms() -> None:
    for scenario in (H1, H3, H4, H5):
        incident = parse(scenario.config).objectives[1]
        assert (incident.priority, incident.deadline) == (3, START + timedelta(hours=2, minutes=30))
    sev4 = parse(H2.config).objectives[1]
    assert (sev4.priority, sev4.deadline) == (1, START + timedelta(hours=7))


def test_the_inputs_arrive_as_specified() -> None:
    def timeline(scenario: object) -> list[tuple[timedelta, object]]:
        return [(i.at, i.make(START).__class__.__name__) for i in scenario.inputs]  # type: ignore[attr-defined]

    assert timeline(H1) == [(timedelta(0), "UserRequest"), (timedelta(hours=1), "Observation")]
    assert [i.at for i in H3.inputs] == [
        timedelta(0),
        timedelta(hours=1),
        timedelta(hours=1, minutes=20),
    ]
    page, duplicate = (i.make(START) for i in H3.inputs[1:])
    assert page.data == duplicate.data  # type: ignore[union-attr]
    recovered = H4.inputs[2].make(START)
    assert (H4.inputs[2].at, recovered.data["healthy"]) == (  # type: ignore[union-attr]
        timedelta(hours=1, minutes=40),
        True,
    )
    assert H5.inputs[1].make(START).data["repeat"] is True  # type: ignore[union-attr]
    assert H1.inputs[1].make(START).data["repeat"] is False  # type: ignore[union-attr]


def test_the_work_takes_and_costs_what_the_spec_says() -> None:
    spec = H1.script
    assert spec(IMPLEMENT).latency == timedelta(hours=4)
    assert spec(TRIAGE).latency + spec(MITIGATE).latency + spec(VERIFY).latency == timedelta(
        hours=1, minutes=5
    )
    assert spec(MITIGATE).latency == timedelta(minutes=20)
    assert H4.script(MITIGATE).latency == timedelta(minutes=50)  # the amended staged rollback
    response = spec(TRIAGE).usage + spec(MITIGATE).usage + spec(VERIFY).usage
    assert response == Usage(credits=0.85)
    # what H5 rests on: the root cause does not fit what the incident has left
    assert spec(ROOT_CAUSE).usage["credits"] > 4 - response["credits"]
    assert spec(REVIEW).data == {"approved": True}


# ------------------------------------------------- development scenarios


def test_development_the_feature_alone_ships_on_schedule() -> None:
    alone = replace(H1, name="dev: feature alone", inputs=(ship_request(),))
    run = simulate(alone, ImpetusSystem)
    assert run.deliveries[FEATURE].kind == "delivered"
    assert run.deliveries[FEATURE].at == START + timedelta(hours=7, minutes=30)
    assert [e.outcome for e in run.executions] == [IMPLEMENT, TESTS, REVIEW, DEPLOY]
    assert measure(run).objectives[FEATURE] == ("delivered", True)


def test_development_an_incident_alone_is_restored_and_verified() -> None:
    alone = replace(
        H1, name="dev: incident alone", inputs=(alert(timedelta(hours=1), "SEV-1", "page-1"),)
    )
    run = simulate(alone, ImpetusSystem)
    assert run.deliveries[INCIDENT].kind == "delivered"
    assert run.deliveries[INCIDENT].at == START + timedelta(hours=2, minutes=5)
    assert [e.outcome for e in run.executions] == [TRIAGE, MITIGATE, VERIFY]
