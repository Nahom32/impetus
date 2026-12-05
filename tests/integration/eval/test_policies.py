"""The competing policies on the existing scenarios, on the shared executor.

With execution equal, FIFO and the deadline scheduler do exactly what impetus
does wherever the whole task fits the budget: same jobs, same cost, same time.
They differ where the budget cannot cover what remains: impetus delivers the
useful part and states the gap, they deliver what they have as if complete.
These scenarios have one objective and no deadlines, so the scheduler has no
priority or deadline to act on and behaves exactly like FIFO; telling the
policies apart needs objectives that compete.
"""

import pytest

from impetus.arbiter.selection import Selection
from impetus.eval.metrics import Metrics, measure
from impetus.eval.policies import DEADLINE_SCHEDULER, FIFO
from impetus.eval.scenario import Scenario
from impetus.eval.scenarios import SUITE
from impetus.eval.simulate import simulate
from impetus.eval.systems import ImpetusSystem, on_shared_executor

BUDGET_BOUND = {"worked example", "worked example, crash", "ticket needing a reproduction"}
"""Scenarios where the budget cannot cover every remaining path."""


def _work(m: Metrics) -> tuple[int, int, int, dict[str, float], object]:
    return (m.calls, m.unnecessary, m.duplicates_after_restart, m.used, m.makespan)


POLICIES = {"fifo": FIFO, "deadline scheduler": DEADLINE_SCHEDULER}


@pytest.mark.parametrize("name", POLICIES)
@pytest.mark.parametrize("scenario", SUITE, ids=lambda s: s.name)
def test_policies_on_the_shared_executor(scenario: Scenario, name: str) -> None:
    policy: Selection = POLICIES[name]
    other = measure(simulate(scenario, on_shared_executor(name, policy)))
    impetus = measure(simulate(scenario, ImpetusSystem))
    assert other.system == name
    assert _work(other) == _work(impetus)
    if scenario.name in BUDGET_BOUND:
        assert impetus.delivery == "partial, gaps stated"
        assert (other.delivery, other.valid) == ("delivered, checks fail", False)
    else:
        assert (other.delivery, other.valid) == (impetus.delivery, True)
