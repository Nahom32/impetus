from typing import Any

import pytest

from impetus.motives.builtin.suggestions import SUGGESTION_TASK, ModelSuggestions
from impetus.motives.interpret.layered import LayeredInterpreter
from impetus.motives.interpret.model import ModelInterpreter
from impetus.motives.interpret.rules import RuleInterpreter
from impetus.runtime.config import ConfigError
from impetus.runtime.semantic import build_semantics, parse_semantic
from tests.fakes import FakeEmbedder, FakeModelClient

RULE = {
    "pattern": "split (?P<split>[a-z0-9-]+)",
    "claim": "uses eval split {split}",
    "refs": ["split"],
}


class Counting:
    def __init__(self) -> None:
        self.models = 0
        self.embedders = 0

    def model(self) -> FakeModelClient:
        self.models += 1
        return FakeModelClient.always('{"findings": []}')

    def embedder(self) -> FakeEmbedder:
        self.embedders += 1
        return FakeEmbedder({})


def build(raw: dict[str, Any], counts: Counting | None = None) -> Any:
    counts = counts or Counting()
    return build_semantics(parse_semantic(raw), model=counts.model, embedder=counts.embedder)


def test_off_by_default_and_builds_nothing() -> None:
    counts = Counting()
    for raw in ({}, {"enabled": False, "layers": ["model"], "model_task": "x", "matcher": True}):
        semantics = build(raw, counts)
        assert semantics.interpreters == []
        assert semantics.matcher is None
        assert semantics.motives == []
    assert (counts.models, counts.embedders) == (0, 0)


def test_one_layer_is_used_directly() -> None:
    [rules] = build({"enabled": True, "layers": ["rules"], "rules": [RULE]}).interpreters
    assert isinstance(rules, RuleInterpreter)


def test_layers_run_in_the_configured_order() -> None:
    counts = Counting()
    semantics = build(
        {
            "enabled": True,
            "layers": ["rules", "similarity", "model"],
            "confident": 0.7,
            "rules": [RULE],
            "exemplars": [{"text": "run C is queued", "claim": "a run is waiting"}],
            "model_task": "find new explainers",
        },
        counts,
    )
    [layered] = semantics.interpreters
    assert isinstance(layered, LayeredInterpreter)
    assert layered.version == "1|rules@1,similarity@1+fake-embedder-1,model@1+fake/fake-model-1"
    assert (counts.models, counts.embedders) == (1, 1)


def test_suggestions_and_matcher_thresholds() -> None:
    counts = Counting()
    semantics = build(
        {
            "enabled": True,
            "layers": ["model"],
            "suggestions": {"minimum_confidence": 0.7},
            "matcher": {"threshold": 0.9},
        },
        counts,
    )
    [interpreter] = semantics.interpreters
    assert isinstance(interpreter, ModelInterpreter)
    assert interpreter.task == SUGGESTION_TASK  # the default task when suggesting
    [motive] = semantics.motives
    assert isinstance(motive, ModelSuggestions)
    assert motive.minimum_confidence == 0.7
    assert semantics.matcher is not None
    assert (counts.models, counts.embedders) == (1, 1)


def test_a_switched_off_table_is_off() -> None:
    assert (
        build({"enabled": True, "layers": ["rules"], "rules": [RULE], "matcher": False}).matcher
        is None
    )


def test_a_matcher_alone_needs_no_model() -> None:
    counts = Counting()
    semantics = build({"enabled": True, "matcher": True}, counts)
    assert semantics.interpreters == []
    assert semantics.matcher is not None
    assert (counts.models, counts.embedders) == (0, 1)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"enabled": True}, "names no layers and no matcher"),
        ({"layers": ["vibes"]}, r"unknown layer\(s\) \['vibes'\]"),
        ({"layers": ["rules", "rules"]}, "lists a layer twice"),
        ({"confident": 1.5}, "interpretation.confident must be between 0 and 1"),
        ({"matcher": {"threshold": 0}}, "interpretation.matcher.threshold must be between 0 and 1"),
        ({"rules": [{"pattern": "(", "claim": "x"}]}, r"interpretation.rules\[0\]"),
        ({"rules": [RULE | {"refs": ["nope"]}]}, "not named groups"),
        ({"suggestions": {"minimum": 1}}, r"unknown key\(s\) in interpretation.suggestions"),
        ({"colour": "red"}, r"unknown key\(s\) in interpretation"),
    ],
)
def test_invalid_settings(raw: dict[str, Any], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        parse_semantic(raw)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"enabled": True, "layers": ["rules"]}, r"needs \[\[interpretation.rules\]\]"),
        ({"enabled": True, "layers": ["similarity"]}, r"needs \[\[interpretation.exemplars\]\]"),
        ({"enabled": True, "layers": ["model"]}, "needs interpretation.model_task"),
    ],
)
def test_layers_need_their_inputs(raw: dict[str, Any], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        build(raw)
