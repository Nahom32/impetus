"""The competing policies on the existing scenarios, on the shared executor.

With execution equal, FIFO does exactly what impetus does wherever the whole
task fits the budget: same jobs, same cost, same time. It differs where the
budget cannot cover what remains: impetus delivers the useful part and states
the gap, FIFO delivers what it has as if complete.
"""

import pytest

from impetus.eval.metrics import Metrics, measure
from impetus.eval.policies import FIFO
from impetus.eval.scenario import Scenario
from impetus.eval.scenarios import SUITE
from impetus.eval.simulate import simulate
from impetus.eval.systems import ImpetusSystem, on_shared_executor

BUDGET_BOUND = {"worked example", "worked example, crash", "ticket needing a reproduction"}
"""Scenarios where the budget cannot cover every remaining path."""


def _work(m: Metrics) -> tuple[int, int, int, dict[str, float], object]:
    return (m.calls, m.unnecessary, m.duplicates_after_restart, m.used, m.makespan)


@pytest.mark.parametrize("scenario", SUITE, ids=lambda s: s.name)
def test_fifo_on_the_shared_executor(scenario: Scenario) -> None:
    fifo = measure(simulate(scenario, on_shared_executor("fifo", FIFO)))
    impetus = measure(simulate(scenario, ImpetusSystem))
    assert fifo.system == "fifo"
    assert _work(fifo) == _work(impetus)
    if scenario.name in BUDGET_BOUND:
        assert impetus.delivery == "partial, gaps stated"
        assert (fifo.delivery, fifo.valid) == ("delivered, checks fail", False)
    else:
        assert (fifo.delivery, fifo.valid) == (impetus.delivery, True)
