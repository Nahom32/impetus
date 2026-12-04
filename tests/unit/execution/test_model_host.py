from impetus.core.budget import Allowance, Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import GoalId, JobId, attempt_id
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import GoalStore
from impetus.core.records import OutcomeStatus
from impetus.events.apply import EventProcessor
from impetus.execution.executor import JobStatus
from impetus.execution.host import Host, HostExecutor
from impetus.execution.model_host import ModelHost
from impetus.runtime.execution import ExecutionStage
from tests.factories import OBJ, goal
from tests.fakes import FakeModelClient
from tests.unit.execution.helpers import pending

G = GoalId("g")
AID = attempt_id(G, 1)
TOKENS = Allowance(goal_id=G, amount=Usage(model_tokens=500))


def dispatch(host: ModelHost, allowance: Allowance = TOKENS) -> HostExecutor:
    executor = HostExecutor(host, name="model")
    g = goal("g", GoalState.ACTIVE, allowance=allowance, attempts=1)
    executor.dispatch(g, allowance, AID)
    return executor


def test_satisfies_the_host_protocol(clock: ManualClock) -> None:
    assert isinstance(ModelHost(FakeModelClient.always("ok"), clock), Host)


def test_dispatch_only_queues_the_call(clock: ManualClock) -> None:
    client = FakeModelClient.always("splits match")
    host = ModelHost(client, clock)
    dispatch(host)
    assert client.calls == []
    job = host.lookup(AID)
    assert job is not None
    assert (job.job_id, job.status) == (JobId("fake-1"), JobStatus.QUEUED)


def test_the_reply_becomes_the_result_and_its_usage_the_cost(clock: ManualClock) -> None:
    client = FakeModelClient.always("  both runs use split v2  ")
    host = ModelHost(client, clock)
    executor = dispatch(host)

    queued, done = executor.reports()
    assert queued.outcome.status is OutcomeStatus.PROGRESS
    assert done.outcome.status is OutcomeStatus.SUCCEEDED
    assert [e.claim for e in done.outcome.evidence] == ["both runs use split v2"]
    assert done.outcome.usage == client.estimate(client.calls[0])  # what the fake charged
    assert client.calls[0].startswith("Goal: outcome of g\n")
    assert executor.reports() == []
    assert len(client.calls) == 1


def test_a_call_over_the_allowance_is_not_made(clock: ManualClock) -> None:
    client = FakeModelClient.always("ok")
    executor = dispatch(
        ModelHost(client, clock), Allowance(goal_id=G, amount=Usage(model_tokens=3))
    )
    _, failed = executor.reports()
    assert failed.outcome.status is OutcomeStatus.FAILED
    assert failed.outcome.usage == Usage()
    assert failed.outcome.evidence[0].claim.startswith("not run: the model call would cost")
    assert client.calls == []


def test_a_failed_call_fails_the_job(clock: ManualClock) -> None:
    def broken(_: str) -> str:
        raise TimeoutError("provider timed out")

    executor = dispatch(ModelHost(FakeModelClient(reply=broken), clock))
    _, failed = executor.reports()
    assert failed.outcome.status is OutcomeStatus.FAILED
    assert failed.outcome.evidence[0].claim == "model call failed: provider timed out"


def test_end_to_end_the_call_is_charged_to_the_objective(
    store: GoalStore, clock: ManualClock
) -> None:
    pending(store, "g", amount=Usage(model_tokens=500))
    client = FakeModelClient.always("both runs use split v2")
    execution = ExecutionStage(
        store, EventProcessor(store, clock), HostExecutor(ModelHost(client, clock))
    )
    execution.send()
    execution.collect()

    cost = client.estimate(client.calls[0])  # what the fake charged
    snap = store.snapshot()
    assert snap.objective(OBJ).budget.spent == cost
    g = snap.goal(G)
    assert g.evidence[0].claim == "both runs use split v2"
    assert g.allowance is not None
    assert g.allowance.amount == Usage(model_tokens=500) - cost


def test_end_to_end_a_goal_without_a_token_allowance_cannot_call_the_model(
    store: GoalStore, clock: ManualClock
) -> None:
    pending(store, "g")  # an allowance in GPU hours only
    client = FakeModelClient.always("ok")
    execution = ExecutionStage(
        store, EventProcessor(store, clock), HostExecutor(ModelHost(client, clock))
    )
    execution.send()
    execution.collect()
    assert client.calls == []
    assert store.snapshot().goal(G).evidence[-1].claim == f"attempt {AID} failed"
    assert store.snapshot().objective(OBJ).budget.spent == Usage()


def test_a_structured_reply_carries_facts_into_the_evidence(clock: ManualClock) -> None:
    reply = (
        '```json\n{"succeeded": true, "summary": "splits match",'
        ' "data": {"eval_split": "split-1", "gone": null}}\n```'
    )
    client = FakeModelClient.always(reply)
    executor = dispatch(ModelHost(client, clock, structured=True))
    _, done = executor.reports()
    assert done.outcome.status is OutcomeStatus.SUCCEEDED
    [evidence] = done.outcome.evidence
    assert (evidence.claim, dict(evidence.data)) == ("splits match", {"eval_split": "split-1"})


def test_a_structured_reply_can_report_failure(clock: ManualClock) -> None:
    client = FakeModelClient.always(
        '{"succeeded": false, "summary": "the run crashed", "data": {}}'
    )
    _, done = dispatch(ModelHost(client, clock, structured=True)).reports()
    assert done.outcome.status is OutcomeStatus.FAILED
    assert done.outcome.evidence[0].claim == "the run crashed"


def test_a_malformed_structured_reply_fails_the_job_and_is_kept(clock: ManualClock) -> None:
    host = ModelHost(FakeModelClient.always("Sure! The splits match."), clock, structured=True)
    _, done = dispatch(host).reports()
    assert done.outcome.status is OutcomeStatus.FAILED
    assert done.outcome.evidence[0].claim.startswith("malformed reply: not JSON")
    assert host.malformed == [(AID, "Sure! The splits match.")]
