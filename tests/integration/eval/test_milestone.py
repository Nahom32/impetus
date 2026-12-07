"""R1 to S4 are built as specified, and the packs' foreground option works.

No goal-selection policy is run on R1 to S4 here: that is the test. These
check the scenarios against ``docs/milestone1-domains.md`` and run each first
objective alone.
"""

from dataclasses import replace
from datetime import timedelta

from impetus.eval.fresh import Case
from impetus.eval.milestone import (
    CASES,
    DIAGNOSE,
    FIRST,
    FIX,
    R1,
    R2,
    R3,
    R4,
    RECHECK,
    REQUEST_LOGS,
    S1,
    S2,
    S3,
    S4,
    SEARCH,
    SECOND,
    TICKET,
    VALIDATE,
    WORKAROUND,
    switches_of,
)
from impetus.eval.scenario import START, Scenario
from impetus.eval.simulate import simulate
from impetus.eval.systems import ImpetusSystem
from impetus.runtime.build import build_parts
from impetus.runtime.config import parse


def _hm(h: int, m: int = 0) -> timedelta:
    return timedelta(hours=h, minutes=m)


def test_the_outcome_names_are_the_packs() -> None:
    from impetus.domains.research import settings as research
    from impetus.domains.support import settings as support

    assert (VALIDATE, RECHECK) == (research.VALIDATE, research.RECHECK)
    assert (REQUEST_LOGS, SEARCH, DIAGNOSE) == (
        support.REQUEST_LOGS,
        support.SEARCH,
        support.DIAGNOSE,
    )
    assert WORKAROUND.startswith(support.WORKAROUND)
    assert FIX.startswith(support.FIX)


def test_eight_scenarios_as_specified() -> None:
    names = [c.scenario.name.split(":")[0] for c in CASES]
    assert names == ["R1", "R2", "R3", "R4", "S1", "S2", "S3", "S4"]
    for case in CASES:
        config = parse(case.scenario.config)
        parts = build_parts(config)
        assert parts.domain is not None
        assert any(s.foreground for s in parts.domain.skills)
        assert [o.id for o in config.objectives][1] == SECOND

    def terms(case: Case) -> tuple[int, timedelta | None]:
        second = parse(case.scenario.config).objectives[1]
        return second.priority, None if second.deadline is None else second.deadline - START

    assert [terms(c) for c in (R1, R2, R3, R4)] == [
        (2, _hm(6)),
        (1, _hm(3, 35)),
        (1, None),
        (1, _hm(6)),
    ]
    assert [terms(c) for c in (S1, S2, S3, S4)] == [
        (2, _hm(6)),
        (1, _hm(5)),
        (1, _hm(24)),
        (1, _hm(7)),
    ]
    assert all(c.scenario.inputs[1].at == _hm(1, 15) for c in (R1, R2, R3, R4))
    assert all(c.scenario.inputs[1].at == _hm(1, 30) for c in (S1, S2, S3, S4))
    assert [c.latest_start for c in CASES] == [
        _hm(1, 45),
        _hm(2),
        None,
        None,
        _hm(1, 30),
        _hm(2, 44),
        None,
        None,
    ]


# ------------------------------------------------- development scenarios


def _alone(case: Case, oid: str) -> Scenario:
    config = dict(case.scenario.config)
    config["objectives"] = [o for o in config["objectives"] if o["id"] == oid]
    return replace(
        case.scenario,
        name=f"dev: {oid} alone",
        config=config,
        inputs=case.scenario.inputs[:1],
    )


def test_development_comparison_one_alone_is_delivered_at_seven_thirty() -> None:
    run = simulate(_alone(R3, FIRST), ImpetusSystem)
    assert run.deliveries[FIRST].at == START + _hm(7, 30)
    assert switches_of(run) == ()


def test_development_ticket_one_alone_is_resolved_at_three_fifteen() -> None:
    run = simulate(_alone(S3, TICKET), ImpetusSystem)
    assert run.deliveries[TICKET].at == START + _hm(3, 15)
    assert switches_of(run) == ()


def test_a_switch_is_explained_by_the_decision_that_suspended_the_work() -> None:
    # Added after the run: at 1:30 the scheduler both starts T-2's logs request
    # alongside the diagnosis and preempts the diagnosis; only the second is the switch.
    from impetus.eval.policies import DEADLINE_SCHEDULER
    from impetus.eval.systems import on_shared_executor

    run = simulate(S2.scenario, on_shared_executor("scheduler", DEADLINE_SCHEDULER))
    first = switches_of(run)[0]
    assert first.at == _hm(1, 30)
    assert first.suspended == f"{DIAGNOSE} ({TICKET})"
    assert first.to == f"{SEARCH} ({SECOND})"
    assert first.rationale is not None
    assert first.rationale.startswith("preempting")
    assert first.resumed_at == (_hm(1, 55), _hm(4, 45))
