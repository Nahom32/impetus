"""Semantic interpretation settings, off by default.

With ``[interpretation] enabled = false`` (or no table at all) no interpreter
runs, no matcher aligns proposals, and no model or embedder is constructed, so
a plain setup needs neither. When enabled, ``layers`` chooses which
interpreters run and in what order; the usual order is the cheapest first:
``rules`` for known formats, ``similarity`` against exemplars, and the
``model`` for what neither recognises. Several layers are combined so a later
layer runs only when earlier ones are not confident.

Example::

    [interpretation]
    enabled = true
    layers = ["rules", "model"]
    confident = 0.8                     # layer confidence that settles an event
    model_task = "Identify any new explainer the user wants compared"
                                        # defaults to the suggestion task with suggestions on
    suggestions = { minimum_confidence = 0.6 }
    matcher = { threshold = 0.85 }      # needs [embedder]

    [[interpretation.rules]]
    pattern = "split (?P<split>[a-z0-9-]+)"
    claim = "uses eval split {split}"
    refs = ["split"]

    [model]
    provider = "anthropic"              # or "minimax", "gemini", "asicloud",
                                        # "openai_compatible", or module:factory
    model = "claude-opus-5-5"           # defaults per provider
    unit = "model_tokens"

    [embedder]                          # for similarity and the matcher
    provider = "gemini"                 # or module:factory
    model = "gemini-embedding-2"
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from impetus.core.protocols import Embedder, Interpreter, ModelClient, Motive
from impetus.motives.builtin.suggestions import SUGGESTION_TASK, ModelSuggestions
from impetus.motives.interpret.layered import LayeredInterpreter
from impetus.motives.interpret.model import ModelInterpreter
from impetus.motives.interpret.rules import Rule, RuleInterpreter
from impetus.motives.interpret.similarity import Exemplar, SimilarityInterpreter
from impetus.motives.matching import OutcomeMatcher
from impetus.runtime.config import ConfigError, Table

LAYERS = ("rules", "similarity", "model")


@dataclass(frozen=True, slots=True)
class SemanticConfig:
    enabled: bool = False
    layers: tuple[str, ...] = ()
    confident: float = 0.8
    rules: tuple[Rule, ...] = ()
    exemplars: tuple[Exemplar, ...] = ()
    similarity_minimum: float = 0.5
    model_task: str = ""
    suggestions: bool = False
    suggestion_minimum: float = 0.5
    matcher: bool = False
    matcher_threshold: float = 0.85


def parse_semantic(raw: Mapping[str, Any]) -> SemanticConfig:
    t = Table(raw, "interpretation")
    enabled = t.flag("enabled", False)
    layers = tuple(t.texts("layers"))
    unknown = [name for name in layers if name not in LAYERS]
    if unknown:
        raise ConfigError(f"interpretation.layers: unknown layer(s) {unknown}; use {list(LAYERS)}")
    if len(set(layers)) != len(layers):
        raise ConfigError("interpretation.layers lists a layer twice")
    suggestions = _optional_table(t, "suggestions")
    matcher = _optional_table(t, "matcher")
    config = SemanticConfig(
        enabled=enabled,
        layers=layers,
        confident=_fraction(t, "confident", 0.8),
        rules=tuple(_rule(r) for r in t.tables("rules")),
        exemplars=tuple(_exemplar(e) for e in t.tables("exemplars")),
        similarity_minimum=_fraction(t, "similarity_minimum", 0.5),
        model_task=t.text("model_task", ""),
        suggestions=suggestions is not None,
        suggestion_minimum=0.5
        if suggestions is None
        else _fraction(suggestions, "minimum_confidence", 0.5),
        matcher=matcher is not None,
        matcher_threshold=0.85 if matcher is None else _fraction(matcher, "threshold", 0.85),
    )
    for sub in (suggestions, matcher):
        if sub is not None:
            sub.done()
    t.done()
    if enabled and not layers and not config.matcher:
        raise ConfigError("interpretation is enabled but names no layers and no matcher")
    return config


def _optional_table(t: Table, key: str) -> Table | None:
    if key not in t.raw:
        return None
    if isinstance(t.raw[key], bool):  # `matcher = true` turns it on with defaults
        return Table({}, t.path(key)) if t.flag(key, False) else None
    return t.table(key)


def _fraction(t: Table, key: str, default: float) -> float:
    value = t.number(key, default)
    if not 0 < value <= 1:
        raise ConfigError(f"{t.path(key)} must be between 0 and 1")
    return value


def _rule(t: Table) -> Rule:
    try:
        rule = Rule.compile(t.text("pattern"), t.text("claim"), *t.texts("refs"))
    except (ValueError, re.error) as exc:
        raise ConfigError(f"{t.where}: {exc}") from None
    t.done()
    return rule


def _exemplar(t: Table) -> Exemplar:
    made = Exemplar(text=t.text("text"), claim=t.text("claim"), data=t.table("data").raw)
    t.done()
    return made


@dataclass
class Semantics:
    """What interpretation adds to the agent."""

    interpreters: list[Interpreter] = field(default_factory=list)
    matcher: OutcomeMatcher | None = None
    motives: list[Motive] = field(default_factory=list)


def build_semantics(
    config: SemanticConfig,
    *,
    model: Callable[[], ModelClient],
    embedder: Callable[[], Embedder],
) -> Semantics:
    """Assemble interpreters, the matcher, and the suggestions motive.

    ``model`` and ``embedder`` are called only if something enabled needs them,
    so a disabled configuration constructs neither.
    """
    if not config.enabled:
        return Semantics()
    layers: list[Interpreter] = []
    for name in config.layers:
        match name:
            case "rules":
                if not config.rules:
                    raise ConfigError("the rules layer needs [[interpretation.rules]]")
                layers.append(RuleInterpreter(config.rules))
            case "similarity":
                if not config.exemplars:
                    raise ConfigError("the similarity layer needs [[interpretation.exemplars]]")
                layers.append(
                    SimilarityInterpreter(
                        embedder(), config.exemplars, minimum=config.similarity_minimum
                    )
                )
            case "model":
                task = config.model_task.strip() or (SUGGESTION_TASK if config.suggestions else "")
                if not task:
                    raise ConfigError("the model layer needs interpretation.model_task")
                layers.append(ModelInterpreter(model(), task))
    interpreters: list[Interpreter] = []
    if len(layers) == 1:
        interpreters = layers
    elif layers:
        interpreters = [LayeredInterpreter(layers, confident=config.confident)]
    return Semantics(
        interpreters=interpreters,
        matcher=OutcomeMatcher(embedder(), threshold=config.matcher_threshold)
        if config.matcher
        else None,
        motives=[ModelSuggestions(minimum_confidence=config.suggestion_minimum)]
        if config.suggestions
        else [],
    )
