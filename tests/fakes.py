"""Deterministic stand-ins for language models and embedders."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from impetus.core.budget import Usage
from impetus.core.records import ModelReply


@dataclass
class FakeModelClient:
    """Replies with ``reply(prompt)``; charges one ``model_tokens`` per prompt word.

    Every call is recorded in ``calls``, so tests can assert a model was or
    wasn't consulted.
    """

    reply: Callable[[str], str]
    provider: str = "fake"
    model: str = "fake-model-1"
    calls: list[str] = field(default_factory=list)

    @classmethod
    def always(cls, text: str) -> "FakeModelClient":
        return cls(reply=lambda _: text)

    def complete(self, prompt: str, *, system: str = "") -> ModelReply:
        self.calls.append(prompt)
        return ModelReply(text=self.reply(prompt), model=self.model, usage=self.estimate(prompt))

    def estimate(self, prompt: str, *, system: str = "") -> Usage:
        return Usage(model_tokens=len((system + " " + prompt).split()))


@dataclass
class FakeEmbedder:
    """Looks texts up in a table of vectors; unknown texts get a unique axis.

    Give paraphrases nearby vectors to stand in for a real embedding model.
    """

    vectors: dict[str, Sequence[float]]
    model: str = "fake-embedder-1"
    calls: list[str] = field(default_factory=list)
    _unknown: dict[str, int] = field(default_factory=dict)

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        self.calls.extend(texts)
        return [self._vector(t) for t in texts]

    def _vector(self, text: str) -> Sequence[float]:
        if text in self.vectors:
            return self.vectors[text]
        axis = self._unknown.setdefault(text, len(self._unknown))
        base = max((len(v) for v in self.vectors.values()), default=0)
        unique = [0.0] * (base + axis + 1)
        unique[-1] = 1.0
        return unique
