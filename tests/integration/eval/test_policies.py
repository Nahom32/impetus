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
from impetus.eval.policies import DEADLINE_SCHEDULER, FIFO, POLICIES, systems
from impetus.eval.scenario import Scenario
from impetus.eval.scenarios import SUITE
from impetus.eval.simulate import simulate
from impetus.eval.systems import ImpetusSystem

BUDGET_BOUND = {"worked example", "worked example, crash", "ticket needing a reproduction"}
"""Scenarios where the budget cannot cover every remaining path."""


def _work(m: Metrics) -> tuple[int, int, int, dict[str, float], object]:
    return (m.calls, m.unnecessary, m.duplicates_after_restart, m.used, m.makespan)


COMPETITORS = {"fifo": FIFO, "deadline scheduler": DEADLINE_SCHEDULER}


def test_the_experiment_compares_impetus_with_both_competitors() -> None:
    assert list(POLICIES) == ["impetus", "fifo", "deadline scheduler"]
    impetus, default = POLICIES["impetus"], Selection()
    for part in ("ranker", "switching", "stopping"):
        assert type(getattr(impetus, part)) is type(getattr(default, part))
    assert [p for name, p in POLICIES.items() if name != "impetus"] == list(COMPETITORS.values())
    made = {name: factory for name, factory in systems().items()}
    assert list(made) == list(POLICIES)


@pytest.mark.parametrize("name", COMPETITORS)
@pytest.mark.parametrize("scenario", SUITE, ids=lambda s: s.name)
def test_policies_on_the_shared_executor(scenario: Scenario, name: str) -> None:
    other = measure(simulate(scenario, systems()[name]))
    impetus = measure(simulate(scenario, ImpetusSystem))
    assert other.system == name
    assert _work(other) == _work(impetus)
    if scenario.name in BUDGET_BOUND:
        assert impetus.delivery == "partial, gaps stated"
        assert (other.delivery, other.valid) == ("delivered, checks fail", False)
    else:
        assert (other.delivery, other.valid) == (impetus.delivery, True)
