"""Matches text to labelled examples by embedding similarity."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from impetus.core.protocols import Embedder
from impetus.core.records import Event, EventKind, Finding, Interpretation
from impetus.core.snapshot import Snapshot
from impetus.motives.interpret.text import cosine, event_text


@dataclass(frozen=True, slots=True)
class Exemplar:
    """An example text and the finding it stands for."""

    text: str
    claim: str
    data: Mapping[str, object] = field(default_factory=dict)


class SimilarityInterpreter:
    """Reports the exemplar most similar to the event's text, with the
    similarity as confidence, if it reaches ``minimum``."""

    def __init__(
        self,
        embedder: Embedder,
        exemplars: Sequence[Exemplar],
        *,
        minimum: float = 0.5,
        name: str = "similarity",
        version: str = "1",
        subscriptions: frozenset[EventKind] = frozenset(EventKind),
    ) -> None:
        if not exemplars:
            raise ValueError("a similarity interpreter needs exemplars")
        self.name = name
        self.version = f"{version}+{embedder.model}"
        self.subscriptions = subscriptions
        self._embedder = embedder
        self._exemplars = tuple(exemplars)
        self._minimum = minimum
        self._vectors: Sequence[Sequence[float]] | None = None

    def interpret(self, event: Event, snapshot: Snapshot) -> Interpretation | None:
        text = event_text(event)
        if not text:
            return None
        if self._vectors is None:
            self._vectors = self._embedder.embed([e.text for e in self._exemplars])
        [query] = self._embedder.embed([text])
        score, best = max(
            ((cosine(query, v), e) for v, e in zip(self._vectors, self._exemplars, strict=True)),
            key=lambda pair: pair[0],
        )
        findings: tuple[Finding, ...] = ()
        if score >= self._minimum:
            confidence = min(max(score, 0.0), 1.0)
            findings = (Finding(claim=best.claim, data=best.data, confidence=confidence),)
        return Interpretation(interpreter=self.name, version=self.version, findings=findings)
