"""Tries interpreters from cheapest to most expensive, stopping when one is sure."""

from collections.abc import Sequence

from impetus.core.budget import Usage
from impetus.core.protocols import Interpreter
from impetus.core.records import Event, EventKind, Interpretation
from impetus.core.snapshot import Snapshot


class LayeredInterpreter:
    """Asks each layer in turn until one is at least ``confident``.

    Typical layers: rules for known formats, then embedding similarity, then a
    language model. Later layers run only when earlier ones aren't sure, so the
    model is consulted for the hard cases alone. If no layer is confident, the
    most confident result is used. Usage and notes from every layer that ran are
    kept, so the cost of the layers that didn't answer is still charged.
    """

    def __init__(
        self,
        layers: Sequence[Interpreter],
        *,
        confident: float = 0.8,
        name: str = "layered",
        version: str = "1",
    ) -> None:
        if not layers:
            raise ValueError("a layered interpreter needs at least one layer")
        self.name = name
        self.version = version + "|" + ",".join(f"{i.name}@{i.version}" for i in layers)
        self.subscriptions: frozenset[EventKind] = frozenset().union(
            *(i.subscriptions for i in layers)
        )
        self._layers = tuple(layers)
        self._confident = confident

    def interpret(self, event: Event, snapshot: Snapshot) -> Interpretation | None:
        ran: list[Interpretation] = []
        for layer in self._layers:
            if event.kind not in layer.subscriptions:
                continue
            result = layer.interpret(event, snapshot)
            if result is None:
                continue
            ran.append(result)
            if result.findings and result.confidence >= self._confident:
                return self._combine(ran, result, f"answered by {layer.name}")
        if not ran:
            return None
        best = max(reversed(ran), key=lambda r: r.confidence)
        return self._combine(ran, best, f"no layer was confident; best was {best.interpreter}")

    def _combine(
        self, ran: list[Interpretation], chosen: Interpretation, note: str
    ) -> Interpretation:
        models = [r.model for r in ran if r.model]
        return Interpretation(
            interpreter=self.name,
            version=self.version,
            findings=chosen.findings,
            usage=sum((r.usage for r in ran), Usage()),
            model=", ".join(dict.fromkeys(models)) or None,
            notes=(*(n for r in ran for n in r.notes), note),
        )
