"""Normalizes raw inputs from every source into typed events."""

from impetus.core.protocols import Clock
from impetus.core.records import Event
from impetus.events.sources import (
    callback,
    cancellation,
    interpretation,
    observation,
    timer,
    user,
)
from impetus.events.sources.callback import Callback
from impetus.events.sources.cancellation import Cancellation
from impetus.events.sources.interpretation import Interpreted
from impetus.events.sources.observation import Observation
from impetus.events.sources.timer import Timer
from impetus.events.sources.user import UserRequest

type RawInput = UserRequest | Observation | Callback | Timer | Cancellation | Interpreted


class EventAdapter:
    """Turns raw inputs into events stamped with provenance and stable IDs.

    Normalizing the same input twice yields the same event ID (except for inputs
    with nothing to key on), so redeliveries are caught when the event is applied.
    """

    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    def normalize(self, raw: RawInput) -> Event:
        received_at = self._clock.now()
        match raw:
            case UserRequest():
                return user.normalize(raw, received_at=received_at)
            case Observation():
                return observation.normalize(raw, received_at=received_at)
            case Callback():
                return callback.normalize(raw, received_at=received_at)
            case Timer():
                return timer.normalize(raw, received_at=received_at)
            case Cancellation():
                return cancellation.normalize(raw, received_at=received_at)
            case Interpreted():
                return interpretation.normalize(raw, received_at=received_at)
