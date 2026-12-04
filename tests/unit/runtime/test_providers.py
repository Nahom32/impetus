from dataclasses import dataclass, field
from typing import Any

import pytest

from impetus.core.budget import Usage
from impetus.core.protocols import ModelClient
from impetus.runtime.config import ConfigError
from impetus.runtime.providers import (
    DEFAULT_MODEL,
    FALLBACK_BETA,
    AnthropicModelClient,
    ModelRefusedError,
    build_embedder,
    build_model,
    model_settings,
)
from tests.fakes import FakeEmbedder, FakeModelClient


@dataclass
class Block:
    type: str
    text: str = ""


@dataclass
class Tokens:
    input_tokens: int
    output_tokens: int


@dataclass
class Details:
    category: str | None


@dataclass
class Response:
    content: list[Block]
    usage: Tokens
    model: str = DEFAULT_MODEL
    stop_reason: str = "end_turn"
    stop_details: Details | None = None


@dataclass
class Messages:
    response: Response
    calls: list[dict[str, Any]] = field(default_factory=list)

    def create(self, **request: Any) -> Response:
        self.calls.append(request)
        return self.response


class FakeAnthropic:
    """The shape of ``anthropic.Anthropic`` that the adapter uses."""

    def __init__(self, response: Response) -> None:
        self.messages = Messages(response)
        self.beta = type("Beta", (), {"messages": Messages(response)})()


REPLY = Response(
    content=[Block("thinking"), Block("text", "both runs "), Block("text", "use split v2")],
    usage=Tokens(input_tokens=120, output_tokens=30),
)


def test_settings_default_to_claude_with_fallbacks() -> None:
    settings = model_settings({})
    assert (settings.provider, settings.model, settings.unit) == (
        "anthropic",
        DEFAULT_MODEL,
        "model_tokens",
    )
    assert settings.fallbacks
    assert settings.effort is None


def test_a_reply_becomes_text_and_token_usage() -> None:
    fake = FakeAnthropic(REPLY)
    client = build_model({"effort": "low", "max_tokens": 2000}, client=fake)
    assert isinstance(client, ModelClient)
    reply = client.complete("check the runs", system="be brief")
    assert reply.text == "both runs use split v2"
    assert reply.usage == Usage(model_tokens=150)
    assert reply.model == DEFAULT_MODEL
    [request] = fake.beta.messages.calls
    assert request == {
        "model": DEFAULT_MODEL,
        "max_tokens": 2000,
        "messages": [{"role": "user", "content": "check the runs"}],
        "system": "be brief",
        "output_config": {"effort": "low"},
        "betas": [FALLBACK_BETA],
        "fallbacks": "default",
    }


def test_without_fallbacks_the_plain_endpoint_is_used() -> None:
    fake = FakeAnthropic(REPLY)
    client = build_model({"fallbacks": False, "unit": "claude_tokens"}, client=fake)
    assert client.complete("x").usage == Usage(claude_tokens=150)
    [request] = fake.messages.calls
    assert "betas" not in request
    assert "system" not in request
    assert fake.beta.messages.calls == []


def test_a_refusal_raises() -> None:
    refused = Response(
        content=[], usage=Tokens(5, 0), stop_reason="refusal", stop_details=Details("cyber")
    )
    client = build_model({}, client=FakeAnthropic(refused))
    with pytest.raises(ModelRefusedError, match="cyber"):
        client.complete("x")


def test_estimates_are_conservative() -> None:
    client = AnthropicModelClient(model_settings({"max_tokens": 100}), FakeAnthropic(REPLY))
    assert client.estimate("abcdefgh", system="abcd") == Usage(model_tokens=3 + 100)


def test_a_missing_sdk_is_explained(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib

    real = importlib.import_module

    def no_anthropic(name: str, *args: Any) -> Any:
        if name == "anthropic":
            raise ImportError(name)
        return real(name, *args)

    monkeypatch.setattr(importlib, "import_module", no_anthropic)
    with pytest.raises(ConfigError, match=r"pip install 'impetus\[anthropic\]'"):
        build_model({})


def make_model(settings: Any) -> FakeModelClient:
    return FakeModelClient.always(f"from {settings.model}")


def make_embedder(options: dict[str, Any]) -> FakeEmbedder:
    return FakeEmbedder({}, model=options["model"])


def not_a_client(_: object) -> object:
    return object()


def test_factory_providers() -> None:
    model = build_model({"provider": "tests.unit.runtime.test_providers:make_model", "model": "m1"})
    assert model.complete("x").text == "from m1"
    embedder = build_embedder(
        {"provider": "tests.unit.runtime.test_providers:make_embedder", "model": "e1"}
    )
    assert embedder.model == "e1"


@pytest.mark.parametrize(
    ("build", "raw", "message"),
    [
        (build_model, {"effort": "huge"}, "model.effort for anthropic must be one of"),
        (
            build_model,
            {"provider": "tests.unit.runtime.test_providers:not_a_client"},
            "no ModelClient",
        ),
        (build_embedder, {}, "embedder.provider is required"),
        (
            build_embedder,
            {"provider": "tests.unit.runtime.test_providers:not_a_client"},
            "no Embedder",
        ),
    ],
)
def test_provider_errors(build: Any, raw: dict[str, Any], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        build(raw)
