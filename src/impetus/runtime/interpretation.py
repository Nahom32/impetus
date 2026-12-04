"""Runs interpreters over applied events and records what they find.

The stage runs after an event has been applied and committed, so an interpreter
that fails, hangs up, or returns nonsense can never stop the raw event from
being recorded. Each interpretation is recorded as an observation event through
the event adapter, keyed by interpreter, version, and source event: before
asking an interpreter, the stage checks whether that key is already recorded,
so replays and restarts reuse stored results instead of calling models again.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from impetus.core.protocols import GoalStore, Interpreter
from impetus.core.records import Event
from impetus.events.apply import Effects, EventProcessor
from impetus.events.dedup import Applied
from impetus.events.sources.interpretation import (
    Interpreted,
    interpretation_event_id,
    is_interpretation,
)


@dataclass(frozen=True, slots=True)
class InterpreterFailure:
    interpreter: str
    reason: str


@dataclass(frozen=True, slots=True)
class StageResult:
    recorded: tuple[Applied[Effects], ...] = ()
    """Interpretations recorded this time."""
    reused: tuple[str, ...] = ()
    """Interpreters whose result for this event was already recorded."""
    failures: tuple[InterpreterFailure, ...] = ()


class InterpretationStage:
    def __init__(
        self, store: GoalStore, processor: EventProcessor, interpreters: Iterable[Interpreter]
    ) -> None:
        self._store = store
        self._processor = processor
        self._interpreters = sorted(interpreters, key=lambda i: i.name)
        names = [i.name for i in self._interpreters]
        if len(set(names)) != len(names):
            raise ValueError(f"interpreter names must be unique: {names}")

    def run(self, event: Event) -> StageResult:
        """Interpret a committed event with every subscribed interpreter."""
        if is_interpretation(event):
            return StageResult()  # interpretations are not interpreted again
        recorded: list[Applied[Effects]] = []
        reused: list[str] = []
        failures: list[InterpreterFailure] = []
        snapshot = self._store.snapshot()
        for interpreter in self._interpreters:
            if event.kind not in interpreter.subscriptions:
                continue
            key = interpretation_event_id(interpreter.name, interpreter.version, event.id)
            if self._store.has_event(key):
                reused.append(interpreter.name)
                continue
            try:
                result = interpreter.interpret(event, snapshot)
            except Exception as exc:
                failures.append(
                    InterpreterFailure(interpreter.name, f"{type(exc).__name__}: {exc}")
                )
                continue
            if result is None:
                continue
            if (result.interpreter, result.version) != (interpreter.name, interpreter.version):
                failures.append(
                    InterpreterFailure(
                        interpreter.name,
                        f"result is labelled {result.interpreter} v{result.version}",
                    )
                )
                continue
            recorded.append(
                self._processor.ingest(Interpreted(source=event, interpretation=result))
            )
        return StageResult(tuple(recorded), tuple(reused), tuple(failures))
