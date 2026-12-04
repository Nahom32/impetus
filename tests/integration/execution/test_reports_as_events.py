"""Executor reports reach the goal store as outcome events, applied exactly once."""

from datetime import timedelta

from impetus.commitment.manager import CommitmentManager
from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import GoalId, JobId, attempt_id
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import GoalStore
from impetus.core.records import EventKind
from impetus.events.apply import EventProcessor
from impetus.execution.simulated import JobSpec, SimulatedExecutor
from impetus.runtime.execution import ExecutionStage, to_callback
from impetus.store.memory import MemoryGoalStore
from tests.factories import OBJ
from tests.unit.execution.helpers import pending

G = GoalId("g")
SPEC = JobSpec(
    latency=timedelta(minutes=30),
    usage=Usage(gpu_hours=2),
    progress_reports=2,
    artifacts=("results/run_c.json",),
    claim="run C finished",
)


def stage(store: GoalStore, clock: ManualClock, executor: SimulatedExecutor) -> ExecutionStage:
    return ExecutionStage(store, EventProcessor(store, clock), executor, channel="sim")


def test_progress_results_artifacts_and_costs_arrive_as_events(
    store: GoalStore, clock: ManualClock
) -> None:
    pending(store, "g")
    execution = stage(store, clock, SimulatedExecutor(clock, SPEC))

    assert execution.send().sent == (attempt_id(G, 1),)
    [ack] = execution.collect().applied
    assert ack.event.kind is EventKind.OUTCOME
    assert ack.event.provenance.source == "sim"
    assert ack.event.provenance.external_ref == "simulator-1/0"
    assert store.snapshot().goal(G).outstanding_jobs == {JobId("simulator-1")}

    clock.advance(timedelta(minutes=30))
    assert len(execution.collect().applied) == 2  # the midway report and the result

    snap = store.snapshot()
    g = snap.goal(G)
    assert g.outstanding_jobs == frozenset()
    assert g.allowance is not None
    assert g.allowance.amount == Usage(gpu_hours=1)
    assert snap.objective(OBJ).budget.spent == Usage(gpu_hours=2)
    claims = [e.claim for e in g.evidence]
    assert claims == ["run C finished", "attempt g/attempt-1 succeeded"]
    assert g.evidence[-1].refs == ("results/run_c.json",)

    with store.transaction() as uow:
        CommitmentManager().review(uow, clock.now())
    assert store.snapshot().goal(G).state is GoalState.SATISFIED


def test_a_failure_is_reported_and_its_cost_settled(store: GoalStore, clock: ManualClock) -> None:
    pending(store, "g")
    execution = stage(store, clock, SimulatedExecutor(clock, SPEC, failure_rate=1.0))
    execution.send()
    clock.advance(timedelta(hours=1))
    execution.collect()
    snap = store.snapshot()
    assert snap.goal(G).evidence[-1].claim == "attempt g/attempt-1 failed"
    assert snap.objective(OBJ).budget.spent == Usage(gpu_hours=2)


def test_shuffled_and_repeated_reports_end_in_the_same_state(clock: ManualClock) -> None:
    def run(**unreliable: object) -> tuple[object, list[object], int]:
        store = MemoryGoalStore(clock=ManualClock(clock.now()))
        local = ManualClock(clock.now())
        pending(store, "g")
        executor = SimulatedExecutor(local, SPEC, seed=7, **unreliable)  # type: ignore[arg-type]
        execution = stage(store, local, executor)
        execution.send()
        order: list[object] = []
        repeats = 0
        for _ in range(2):  # the midway report and the result arrive together
            for applied in execution.collect().applied:
                repeats += applied.duplicate
                order.append(applied.event.payload["sequence"])
            local.advance(timedelta(minutes=30))
        snap = store.snapshot()
        g = snap.goal(G)
        state = (g.outstanding_jobs, g.allowance, g.evidence, snap.objective(OBJ).budget)
        return state, order, repeats

    reliable, in_order, none_repeated = run()
    unreliable, shuffled, repeated = run(reorder=True, redeliver_rate=1.0)
    assert (in_order, none_repeated) == ([0, 1, 2], 0)
    assert shuffled.index(2) < shuffled.index(1)  # the result overtook the progress report
    assert repeated == 3  # every report delivered twice, the repeat skipped
    assert unreliable == reliable


def test_to_callback_keeps_the_report_identity(clock: ManualClock) -> None:
    store = MemoryGoalStore(clock=clock)
    pending(store, "g")
    executor = SimulatedExecutor(clock, SPEC)
    stage(store, clock, executor).send()
    [report] = executor.reports()
    callback = to_callback(report)
    assert (callback.external_ref, callback.sequence, callback.channel) == (
        "simulator-1/0",
        0,
        "executor",
    )
    assert callback.job_id == JobId("simulator-1")
