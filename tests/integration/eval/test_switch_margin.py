"""``switch_margin_minutes`` reaches the agent and changes switching as designed.

Run on R1 to S4 (``docs/milestone1-domains.md``), whose results were reported
before the margin existed. With no margin configured nothing changes; this is
a check of the option, not an evaluation of it as a default.
"""

from dataclasses import replace

import pytest

from impetus.eval.fresh import Case, result_of
from impetus.eval.milestone import CASES, R4, S2, S4, switches_of
from impetus.eval.scenario import Scenario
from impetus.eval.simulate import Run, simulate
from impetus.eval.systems import ImpetusSystem
from impetus.runtime.config import ConfigError


def _with_margin(scenario: Scenario, minutes: float) -> Scenario:
    config = dict(scenario.config)
    config["agent"] = dict(config.get("agent", {})) | {"switch_margin_minutes": minutes}
    return replace(scenario, config=config)


def _run(case: Case, minutes: float | None) -> Run:
    scenario = case.scenario if minutes is None else _with_margin(case.scenario, minutes)
    return simulate(scenario, ImpetusSystem)


def _switch_times(run: Run) -> list[str]:
    return [str(s.at) for s in switches_of(run)]


def test_a_margin_removes_the_unneeded_switch_in_r4() -> None:
    assert _switch_times(_run(R4, None)) == ["1:45:00"]
    for minutes in (0, 30):
        assert _switch_times(_run(R4, minutes)) == []


def test_in_s4_only_a_margin_below_the_counted_wait_removes_the_switch() -> None:
    # The active diagnosis is counted in full (2 h), leaving T-2 exactly 30 min.
    assert _switch_times(_run(S4, 0)) == []
    assert _switch_times(_run(S4, 30)) == ["2:30:00"]


def test_a_margin_keeps_the_needed_switch_in_s2_and_drops_the_early_one() -> None:
    assert _switch_times(_run(S2, None)) == ["1:30:00", "2:30:00"]
    assert _switch_times(_run(S2, 0)) == ["2:30:00"]


@pytest.mark.parametrize("minutes", [0, 30])
@pytest.mark.parametrize("case", CASES, ids=[c.scenario.name[:2] for c in CASES])
def test_every_scenario_stays_valid_with_a_margin(case: Case, minutes: float) -> None:
    assert result_of(case, "impetus", _run(case, minutes)).valid


def test_a_margin_needs_impetus_own_switching_policy() -> None:
    from impetus.core.clock import ManualClock
    from impetus.eval.policies import DEADLINE_SCHEDULER
    from impetus.eval.scenario import START
    from impetus.runtime.build import build
    from impetus.runtime.config import parse
    from impetus.store.memory import MemoryGoalStore

    config = parse(_with_margin(R4.scenario, 30).config)
    clock = ManualClock(START)
    with pytest.raises(ConfigError, match="switch_margin_minutes"):
        build(
            config,
            clock=clock,
            store=MemoryGoalStore(clock=clock),
            selection=DEADLINE_SCHEDULER,
        )
