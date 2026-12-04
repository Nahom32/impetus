from impetus.core.clock import ManualClock
from impetus.core.ids import GoalId, attempt_id
from impetus.core.protocols import GoalStore
from impetus.execution.dispatcher import Dispatcher
from impetus.execution.executor import Executor
from tests.factories import NOW, held
from tests.unit.execution.helpers import RecordingExecutor, pending


def test_recording_executor_satisfies_the_protocol() -> None:
    assert isinstance(RecordingExecutor(), Executor)


def test_sends_pending_requests_oldest_first_and_marks_them_sent(
    store: GoalStore, clock: ManualClock
) -> None:
    pending(store, "a", "b")
    executor = RecordingExecutor()

    delivery = Dispatcher(store, executor).send_pending()

    a, b = attempt_id(GoalId("a"), 1), attempt_id(GoalId("b"), 1)
    assert delivery.sent == (a, b)
    assert executor.calls == [
        (GoalId("a"), held(GoalId("a")), a),
        (GoalId("b"), held(GoalId("b")), b),
    ]
    assert store.pending_dispatches() == []
    request = store.dispatch_request(a)
    assert request is not None
    assert request.sent_at == NOW == clock.now()


def test_nothing_pending_sends_nothing(store: GoalStore) -> None:
    executor = RecordingExecutor()
    assert Dispatcher(store, executor).send_pending().sent == ()
    assert executor.calls == []


def test_a_refused_request_stays_pending_and_the_rest_are_sent(store: GoalStore) -> None:
    pending(store, "a", "b")
    executor = RecordingExecutor(refuse={GoalId("a")})
    dispatcher = Dispatcher(store, executor)

    delivery = dispatcher.send_pending()
    assert delivery.sent == (attempt_id(GoalId("b"), 1),)
    [failure] = delivery.failures
    assert failure.attempt_id == attempt_id(GoalId("a"), 1)
    assert failure.reason == "ConnectionError: executor unavailable"
    assert [r.goal_id for r in store.pending_dispatches()] == [GoalId("a")]

    executor.refuse.clear()
    assert dispatcher.send_pending().sent == (attempt_id(GoalId("a"), 1),)
    assert store.pending_dispatches() == []


def test_sent_requests_are_not_sent_again(store: GoalStore) -> None:
    pending(store, "a")
    executor = RecordingExecutor()
    dispatcher = Dispatcher(store, executor)
    dispatcher.send_pending()
    assert dispatcher.send_pending().sent == ()
    assert len(executor.calls) == 1
