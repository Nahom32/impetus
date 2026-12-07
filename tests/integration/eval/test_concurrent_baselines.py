"""Concurrent baselines for the main evaluation (``docs/concurrent-baselines.md``),
in simulation: no model is called."""

from impetus.eval.baseline import ConcurrentQueue, QueueBaseline
from impetus.eval.concurrent import FIFO_SHARED, SYSTEMS, Level2, render, simulate
from impetus.eval.metrics import measure
from impetus.eval.scenarios import THREE_AGREEING, THREE_WITH_CRASHES
from impetus.eval.simulate import simulate as run


def test_the_concurrent_queue_starts_independent_runs_together() -> None:
    queued = run(THREE_AGREEING, QueueBaseline)
    concurrent = run(THREE_AGREEING, ConcurrentQueue)
    starts = sorted(e.started_at for e in concurrent.executions)
    assert starts[0] == starts[2]  # explainers A, B, and C start at once
    assert measure(concurrent).makespan < measure(queued).makespan
    assert measure(concurrent).system == "concurrent queue"


def test_the_concurrent_queue_still_restarts_whatever_was_running() -> None:
    m = measure(run(THREE_WITH_CRASHES, ConcurrentQueue))
    assert m.duplicates_after_restart > 0


def test_every_system_runs_every_main_scenario() -> None:
    results = simulate()
    assert len(results) == 8
    for _, metrics in results:
        assert [m.system for m in metrics] == list(SYSTEMS)
    assert FIFO_SHARED in SYSTEMS


def test_the_report_lists_every_system() -> None:
    text = render(simulate(), [], {})
    assert text.startswith("# Concurrent baselines for the main evaluation")
    for name in SYSTEMS:
        assert f"| {name} |" in text
    assert Level2 is not None
