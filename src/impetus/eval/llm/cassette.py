"""Record and replay model and embedder calls.

A cassette is a JSON file of replies keyed by provider, model, system prompt,
and prompt. Each key holds a list of samples: repeated runs of a scenario use
sample 0, 1, 2, ... so the variation between live calls is preserved, and
replaying sample ``k`` always gives the same reply. Recording reuses a sample
already on file instead of paying for it again.
"""

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from impetus.core.budget import Usage
from impetus.core.protocols import Embedder, ModelClient
from impetus.core.records import ModelReply

FORMAT = 1


class Mode(StrEnum):
    REPLAY = "replay"
    RECORD = "record"


class CassetteMissError(LookupError):
    """Replaying needs a reply that was never recorded; record it first."""


def _key(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:32]


@dataclass
class Cassette:
    path: Path
    entries: dict[str, list[Any]] = field(default_factory=dict)
    changed: bool = False
    used: set[tuple[str, int]] = field(default_factory=set)
    """Which (prompt, sample) replies this run asked for."""

    @classmethod
    def open(cls, path: Path) -> "Cassette":
        if not path.exists():
            return cls(path)
        data = json.loads(path.read_text())
        if data.get("format") != FORMAT:
            raise ValueError(f"{path} is not a format-{FORMAT} cassette")
        return cls(path, {k: list(v) for k, v in data["entries"].items()})

    def save(self) -> None:
        if not self.changed:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        body = {"format": FORMAT, "entries": dict(sorted(self.entries.items()))}
        self.path.write_text(json.dumps(body, indent=1, sort_keys=True) + "\n")
        self.changed = False

    def get(self, key: str, sample: int) -> Any | None:
        self.used.add((key, sample))
        samples = self.entries.get(key, [])
        return samples[sample] if sample < len(samples) else None

    def prune(self) -> int:
        """Drop replies this run never asked for, e.g. to prompts that have since
        changed. Only sensible after a complete run. Returns how many went."""
        dropped = 0
        for key in list(self.entries):
            samples = self.entries[key]
            kept = [v if (key, i) in self.used else None for i, v in enumerate(samples)]
            dropped += sum(
                1 for a, b in zip(samples, kept, strict=True) if a is not None and b is None
            )
            while kept and kept[-1] is None:
                kept.pop()
            if kept:
                self.entries[key] = kept
            else:
                del self.entries[key]
        if dropped:
            self.changed = True
        return dropped

    def put(self, key: str, sample: int, value: Any) -> None:
        """Record sample ``sample`` for ``key``. Samples may be recorded out of
        order (a prompt first reached in sample 2, say); gaps are kept as null."""
        samples = self.entries.setdefault(key, [])
        samples.extend([None] * (sample + 1 - len(samples)))
        if samples[sample] is not None:
            raise ValueError(f"sample {sample} is already recorded for this prompt")
        samples[sample] = value
        self.changed = True


@dataclass
class Tally:
    """What the calls made through a recorder cost."""

    calls: int = 0
    live_calls: int = 0
    misses: int = 0
    """Replies needed but not recorded. Callers may swallow the error (an
    interpreter's failure does not stop the agent), so it is counted here too."""
    usage: Usage = field(default_factory=Usage)


class LiveBudgetExceededError(RuntimeError):
    """A live call would go past the tokens allowed for live calls to a model."""


@dataclass
class LiveLimit:
    """How many tokens live calls to one model may use in all; shared by every
    recorder of that model, so the cap holds across samples and levels."""

    tokens: float
    spent: float = 0.0


class RecordedModel:
    """A ``ModelClient`` that replays recorded replies, or records live ones.

    With a ``limit``, a live call is refused once the model's live calls have
    used that many tokens; what was recorded so far stays recorded."""

    def __init__(
        self,
        cassette: Cassette,
        *,
        provider: str,
        model: str,
        live: ModelClient | None = None,
        mode: Mode = Mode.REPLAY,
        sample: int = 0,
        limit: LiveLimit | None = None,
    ) -> None:
        if mode is Mode.RECORD and live is None:
            raise ValueError("recording needs a live model client")
        self._limit = limit
        self.provider = provider
        self.model = model
        self._cassette = cassette
        self._live = live
        self._mode = mode
        self._sample = sample
        self.tally = Tally()

    def complete(self, prompt: str, *, system: str = "") -> ModelReply:
        key = _key("model", self.provider, self.model, system, prompt)
        stored = self._cassette.get(key, self._sample)
        if stored is None:
            if self._mode is Mode.REPLAY or self._live is None:
                self.tally.misses += 1
                raise CassetteMissError(
                    f"no recorded reply (sample {self._sample}) for {self.provider}/{self.model};"
                    " run with --record"
                )
            if self._limit is not None and self._limit.spent >= self._limit.tokens:
                raise LiveBudgetExceededError(
                    f"live calls to {self.provider}/{self.model} have used"
                    f" {self._limit.spent:.0f} of the {self._limit.tokens:.0f} tokens allowed"
                )
            reply = self._live.complete(prompt, system=system)
            if self._limit is not None:
                self._limit.spent += reply.usage["model_tokens"]
            stored = {"text": reply.text, "model": reply.model, "usage": reply.usage.as_dict()}
            self._cassette.put(key, self._sample, stored)
            self._cassette.save()  # a paid reply is never lost to a later failure
            self.tally.live_calls += 1
        reply = ModelReply(text=stored["text"], model=stored["model"], usage=Usage(stored["usage"]))
        self.tally.calls += 1
        self.tally.usage = self.tally.usage + reply.usage
        return reply

    def estimate(self, prompt: str, *, system: str = "") -> Usage:
        if self._live is not None:
            return self._live.estimate(prompt, system=system)
        return Usage(model_tokens=len(system + prompt) // 4 + 2000)


class RecordedEmbedder:
    """An ``Embedder`` that replays recorded vectors, or records live ones."""

    def __init__(
        self,
        cassette: Cassette,
        *,
        model: str,
        live: Embedder | None = None,
        mode: Mode = Mode.REPLAY,
    ) -> None:
        if mode is Mode.RECORD and live is None:
            raise ValueError("recording needs a live embedder")
        self.model = model
        self._cassette = cassette
        self._live = live
        self._mode = mode
        self.tally = Tally()

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        keys = [_key("embedding", self.model, t) for t in texts]
        missing = [t for t, k in zip(texts, keys, strict=True) if self._cassette.get(k, 0) is None]
        if missing:
            if self._mode is Mode.REPLAY or self._live is None:
                self.tally.misses += 1
                raise CassetteMissError(
                    f"no recorded embedding for {len(missing)} text(s); run with --record"
                )
            vectors = self._live.embed(missing)
            for text, vector in zip(missing, vectors, strict=True):
                self._cassette.put(
                    _key("embedding", self.model, text), 0, [float(x) for x in vector]
                )
            self._cassette.save()
            self.tally.live_calls += 1
        self.tally.calls += 1
        vectors_out: list[list[float]] = []
        for k in keys:
            stored = self._cassette.get(k, 0)
            assert stored is not None
            vectors_out.append([float(x) for x in stored])
        return vectors_out
