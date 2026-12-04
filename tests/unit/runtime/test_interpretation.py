from dataclasses import dataclass, field

import pytest

from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.protocols import GoalStore
from impetus.core.records import (
    Event,
    EventKind,
    Finding,
    Interpretation,
)
from impetus.core.snapshot import Snapshot
from impetus.events.apply import EventProcessor
from impetus.events.sources.interpretation import interpretation_event_id
from impetus.events.sources.user import UserRequest
from impetus.runtime.interpretation import InterpretationStage, InterpreterFailure
from tests.factories import OBJ, seed


@dataclass
class CountingInterpreter:
    name: str = "intent"
    version: str = "1"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.USER_REQUEST})
    calls: list[Event] = field(default_factory=list)
    label: str | None = None
    fail: bool = False
    skip: bool = False

    def interpret(self, event: Event, snapshot: Snapshot) -> Interpretation | None:
        self.calls.append(event)
        if self.fail:
            raise RuntimeError("model unavailable")
        if self.skip:
            return None
        return Interpretation(
            interpreter=self.label or self.name,
            version=self.version,
            findings=(Finding(claim=f"request: {event.payload['text']}"),),
            usage=Usage(model_tokens=10),
            model="fake-model-1",
        )


@pytest.fixture
def processor(store: GoalStore, clock: ManualClock) -> EventProcessor:
    seed(store, reserved=Usage())
    return EventProcessor(store, clock)


def request(processor: EventProcessor) -> Event:
    applied = processor.ingest(
        UserRequest(principal="ana", text="add a baseline", objective_id=OBJ, message_id="m1")
    )
    return applied.event


def test_records_each_interpretation_once(store: GoalStore, processor: EventProcessor) -> None:
    interpreter = CountingInterpreter()
    stage = InterpretationStage(store, processor, [interpreter])
    event = request(processor)

    first = stage.run(event)
    [recorded] = first.recorded
    assert recorded.event.id == interpretation_event_id("intent", "1", event.id)
    assert store.has_event(recorded.event.id)
    assert store.snapshot().objective(OBJ).budget.spent == Usage(model_tokens=10)

    again = stage.run(event)
    assert again.reused == ("intent",)
    assert again.recorded == ()
    assert len(interpreter.calls) == 1
    assert store.snapshot().objective(OBJ).budget.spent == Usage(model_tokens=10)


def test_new_version_reinterprets(store: GoalStore, processor: EventProcessor) -> None:
    event = request(processor)
    InterpretationStage(store, processor, [CountingInterpreter(version="1")]).run(event)
    newer = CountingInterpreter(version="2")
    result = InterpretationStage(store, processor, [newer]).run(event)
    assert len(result.recorded) == 1
    assert len(newer.calls) == 1


def test_failure_does_not_affect_the_raw_event_or_other_interpreters(
    store: GoalStore, processor: EventProcessor
) -> None:
    event = request(processor)
    broken = CountingInterpreter(name="broken", fail=True)
    working = CountingInterpreter(name="working")
    result = InterpretationStage(store, processor, [broken, working]).run(event)
    assert result.failures == (InterpreterFailure("broken", "RuntimeError: model unavailable"),)
    assert len(result.recorded) == 1
    assert store.has_event(event.id)


def test_failed_interpretation_is_retried_next_time(
    store: GoalStore, processor: EventProcessor
) -> None:
    event = request(processor)
    flaky = CountingInterpreter(fail=True)
    stage = InterpretationStage(store, processor, [flaky])
    stage.run(event)
    flaky.fail = False
    assert len(stage.run(event).recorded) == 1


def test_mislabelled_result_is_rejected(store: GoalStore, processor: EventProcessor) -> None:
    event = request(processor)
    result = InterpretationStage(store, processor, [CountingInterpreter(label="other")]).run(event)
    assert result.recorded == ()
    assert "labelled other v1" in result.failures[0].reason


def test_unsubscribed_and_declining_interpreters(
    store: GoalStore, processor: EventProcessor
) -> None:
    event = request(processor)
    timers = CountingInterpreter(name="timers", subscriptions=frozenset({EventKind.TIMER}))
    declines = CountingInterpreter(name="declines", skip=True)
    result = InterpretationStage(store, processor, [timers, declines]).run(event)
    assert result.recorded == ()
    assert timers.calls == []
    assert len(declines.calls) == 1


def test_interpretations_are_not_interpreted(store: GoalStore, processor: EventProcessor) -> None:
    everything = CountingInterpreter(
        subscriptions=frozenset({EventKind.USER_REQUEST, EventKind.OBSERVATION})
    )
    stage = InterpretationStage(store, processor, [everything])
    [recorded] = stage.run(request(processor)).recorded
    assert stage.run(recorded.event).recorded == ()
    assert len(everything.calls) == 1


def test_interpreter_names_must_be_unique(store: GoalStore, processor: EventProcessor) -> None:
    with pytest.raises(ValueError, match="unique"):
        InterpretationStage(store, processor, [CountingInterpreter(), CountingInterpreter()])
