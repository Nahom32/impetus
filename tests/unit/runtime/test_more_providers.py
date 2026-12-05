"""MiniMax (Anthropic-compatible endpoint) and Gemini adapters, against fakes
with the shape of each SDK."""

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest

from impetus.core.budget import Usage
from impetus.core.protocols import Embedder, ModelClient
from impetus.runtime import providers
from impetus.runtime.config import ConfigError
from impetus.runtime.providers import (
    MINIMAX_BASE_URL,
    ModelRefusedError,
    build_embedder,
    build_model,
    model_settings,
)
from tests.unit.runtime.test_providers import REPLY, FakeAnthropic

# ------------------------------------------------------------------ MiniMax


def test_minimax_defaults() -> None:
    settings = model_settings({"provider": "minimax"})
    assert settings.model == "MiniMax-M4"
    assert settings.api_key_env == "MINIMAX_API_KEY"
    assert not settings.fallbacks


def test_minimax_speaks_the_anthropic_protocol_without_fallbacks() -> None:
    fake = FakeAnthropic(REPLY)
    client = build_model({"provider": "minimax", "effort": "high"}, client=fake)
    assert isinstance(client, ModelClient)
    assert (client.provider, client.model) == ("minimax", "MiniMax-M4")
    reply = client.complete("check the runs", system="be brief")
    assert reply.usage == Usage(model_tokens=150)
    [request] = fake.messages.calls
    assert request["model"] == "MiniMax-M4"
    assert request["output_config"] == {"effort": "high"}
    assert "betas" not in request
    assert fake.beta.messages.calls == []


def test_minimax_client_points_at_its_endpoint_with_its_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    made: dict[str, Any] = {}

    class Anthropic:
        def __init__(self, **options: Any) -> None:
            made.update(options)

    monkeypatch.setattr(
        providers, "_sdk", lambda module, extra: SimpleNamespace(Anthropic=Anthropic)
    )
    monkeypatch.setenv("MINIMAX_API_KEY", "mm-key")
    build_model({"provider": "minimax"})
    assert made == {"base_url": MINIMAX_BASE_URL, "api_key": "mm-key"}

    monkeypatch.delenv("MINIMAX_API_KEY")
    with pytest.raises(ConfigError, match="set MINIMAX_API_KEY"):
        build_model({"provider": "minimax"})


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"provider": "minimax", "fallbacks": True}, "not available with minimax"),
        ({"provider": "minimax", "effort": "minimal"}, "model.effort for minimax"),
        ({"provider": "gemini", "effort": "max"}, "model.effort for gemini"),
        ({"provider": "gemini", "fallbacks": True}, "not available with gemini"),
    ],
)
def test_provider_specific_settings(raw: dict[str, Any], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        model_settings(raw)


# ------------------------------------------------------------------- Gemini


class Types:
    """The shape of ``google.genai.types`` the adapters use."""

    @staticmethod
    def GenerateContentConfig(**fields: Any) -> dict[str, Any]:  # noqa: N802
        return {"config": fields}

    @staticmethod
    def ThinkingConfig(**fields: Any) -> dict[str, Any]:  # noqa: N802
        return {"thinking": fields}

    @staticmethod
    def EmbedContentConfig(**fields: Any) -> dict[str, Any]:  # noqa: N802
        return {"embed": fields}


@dataclass
class Models:
    response: Any = None
    calls: list[dict[str, Any]] = field(default_factory=list)

    def generate_content(self, **request: Any) -> Any:
        self.calls.append(request)
        return self.response

    def embed_content(self, **request: Any) -> Any:
        self.calls.append(request)
        values = [float(len(request["contents"])), 1.0]
        return SimpleNamespace(embeddings=[SimpleNamespace(values=values)])


def gemini_response(
    text: str | None = "both runs use split v2",
    *,
    finish: str = "STOP",
    blocked: str | None = None,
    usage: dict[str, int] | None = None,
) -> Any:
    meta = {"prompt_token_count": 100, "candidates_token_count": 20, "thoughts_token_count": 30}
    return SimpleNamespace(
        text=text,
        candidates=[SimpleNamespace(finish_reason=SimpleNamespace(value=finish))],
        prompt_feedback=SimpleNamespace(block_reason=blocked),
        usage_metadata=SimpleNamespace(**(usage if usage is not None else meta)),
        model_version="gemini-4-hydrogen-001",
    )


def gemini(response: Any, **raw: Any) -> tuple[ModelClient, Models]:
    models = Models(response)
    client = build_model(
        {"provider": "gemini", **raw}, client=SimpleNamespace(models=models), types=Types
    )
    return client, models


def test_gemini_clients_time_out_and_retry_unless_told_otherwise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    made: list[dict[str, Any]] = []

    class Client:
        def __init__(self, **options: Any) -> None:
            made.append(options)

    monkeypatch.setattr(providers, "_sdk", lambda module, extra: SimpleNamespace(Client=Client))
    default = {"http_options": dict(providers.GEMINI_HTTP_OPTIONS)}
    build_model({"provider": "gemini"})
    build_embedder({"provider": "gemini"})
    assert made == [default, default]  # the SDK reads GEMINI_API_KEY itself
    assert providers.GEMINI_HTTP_OPTIONS["timeout"] > 0

    mine = {"timeout": 5_000}
    build_model({"provider": "gemini", "options": {"http_options": mine}})
    assert made[-1] == {"http_options": mine}


def test_gemini_reply_text_thinking_and_usage() -> None:
    client, models = gemini(gemini_response(), effort="low", max_tokens=4000)
    assert (client.provider, client.model) == ("gemini", "gemini-4-hydrogen")
    reply = client.complete("check the runs", system="be brief")
    assert reply.text == "both runs use split v2"
    assert reply.model == "gemini-4-hydrogen-001"
    assert reply.usage == Usage(model_tokens=150)  # thinking tokens included
    [request] = models.calls
    assert request == {
        "model": "gemini-4-hydrogen",
        "contents": "check the runs",
        "config": {
            "config": {
                "max_output_tokens": 4000,
                "system_instruction": "be brief",
                "thinking_config": {"thinking": {"thinking_level": "LOW"}},
            }
        },
    }


def test_gemini_prefers_the_reported_total_and_tolerates_missing_text() -> None:
    client, _ = gemini(gemini_response(None, usage={"total_token_count": 77}))
    reply = client.complete("x")
    assert (reply.text, reply.usage) == ("", Usage(model_tokens=77))


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (gemini_response(blocked="SAFETY"), r"blocked the prompt \(SAFETY\)"),
        (gemini_response(finish="PROHIBITED_CONTENT"), r"stopped the reply \(PROHIBITED_CONTENT\)"),
    ],
)
def test_gemini_blocks_raise(response: Any, message: str) -> None:
    client, _ = gemini(response)
    with pytest.raises(ModelRefusedError, match=message):
        client.complete("x")


def test_gemini_embedder_embeds_each_text_separately() -> None:
    models = Models()
    embedder = build_embedder(
        {"provider": "gemini", "dimensions": 768},
        client=SimpleNamespace(models=models),
        types=Types,
    )
    assert isinstance(embedder, Embedder)
    assert embedder.model == "gemini-embedding-2"
    assert embedder.embed(["ab", "abcd"]) == [[2.0, 1.0], [4.0, 1.0]]
    assert [c["contents"] for c in models.calls] == ["ab", "abcd"]
    assert models.calls[0]["config"] == {"embed": {"output_dimensionality": 768}}


def test_providers_without_embeddings_say_so() -> None:
    for provider in ("anthropic", "minimax"):
        with pytest.raises(ConfigError, match=f"{provider} has no embeddings API"):
            build_embedder({"provider": provider})


def test_missing_sdks_name_the_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib

    real = importlib.import_module

    def missing(name: str, *args: Any) -> Any:
        if name.startswith(("google", "anthropic")):
            raise ImportError(name)
        return real(name, *args)

    monkeypatch.setattr(importlib, "import_module", missing)
    monkeypatch.setenv("MINIMAX_API_KEY", "k")
    with pytest.raises(ConfigError, match=r"impetus\[gemini\]"):
        build_model({"provider": "gemini"})
    with pytest.raises(ConfigError, match=r"impetus\[minimax\]"):
        build_model({"provider": "minimax"})
    with pytest.raises(ConfigError, match=r"impetus\[gemini\]"):
        build_embedder({"provider": "gemini"})


# ------------------------------------------------- OpenAI-compatible / ASI:Cloud


@dataclass
class Completions:
    response: Any
    calls: list[dict[str, Any]] = field(default_factory=list)

    def create(self, **request: Any) -> Any:
        self.calls.append(request)
        return self.response


def chat_response(
    content: str | None = "both runs use split v2",
    *,
    finish: str = "stop",
    usage: dict[str, int] | None = None,
) -> Any:
    return SimpleNamespace(
        choices=[SimpleNamespace(finish_reason=finish, message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(**(usage or {"prompt_tokens": 90, "completion_tokens": 40})),
        model="minimax/hosted-model",
    )


def chat(response: Any, **raw: Any) -> tuple[ModelClient, Completions]:
    completions = Completions(response)
    fake = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    return build_model(
        {"provider": "asicloud", "model": "minimax/hosted-model", **raw}, client=fake
    ), completions


def test_asicloud_defaults_to_minimax_m3() -> None:
    settings = model_settings({"provider": "asicloud"})
    assert settings.model == "minimax/minimax-m3"
    assert settings.base_url == providers.ASI_CLOUD_BASE_URL
    assert settings.api_key_env == "ASI_API_KEY"
    assert model_settings({"provider": "asicloud", "model": "asi1"}).model == "asi1"


def test_openai_compatible_needs_a_model() -> None:
    with pytest.raises(ConfigError, match=r"model\.model is required for openai_compatible"):
        model_settings({"provider": "openai_compatible", "base_url": "http://localhost/v1"})


def test_chat_completions_request_and_usage() -> None:
    client, completions = chat(chat_response(), max_tokens=2048)
    assert (client.provider, client.model) == ("asicloud", "minimax/hosted-model")
    reply = client.complete("check the runs", system="be brief")
    assert reply.text == "both runs use split v2"
    assert reply.usage == Usage(model_tokens=130)
    assert reply.model == "minimax/hosted-model"
    assert completions.calls == [
        {
            "model": "minimax/hosted-model",
            "messages": [
                {"role": "system", "content": "be brief"},
                {"role": "user", "content": "check the runs"},
            ],
            "max_tokens": 2048,
        }
    ]


def test_inline_reasoning_is_removed_and_totals_preferred() -> None:
    client, _ = chat(
        chat_response(
            "<think>compare the splits\nfirst</think>\n\nsplits match", usage={"total_tokens": 99}
        )
    )
    reply = client.complete("x")
    assert (reply.text, reply.usage) == ("splits match", Usage(model_tokens=99))


def test_a_content_filter_raises() -> None:
    client, _ = chat(chat_response(None, finish="content_filter"))
    with pytest.raises(ModelRefusedError, match="content filter"):
        client.complete("x")


def test_openai_client_wiring(monkeypatch: pytest.MonkeyPatch) -> None:
    made: dict[str, Any] = {}

    class OpenAI:
        def __init__(self, **options: Any) -> None:
            made.clear()
            made.update(options)

    monkeypatch.setattr(providers, "_sdk", lambda module, extra: SimpleNamespace(OpenAI=OpenAI))
    monkeypatch.setenv("ASI_API_KEY", "asi-key")
    build_model({"provider": "asicloud", "model": "m"})
    assert made == {"api_key": "asi-key", "base_url": providers.ASI_CLOUD_BASE_URL}

    build_model(
        {"provider": "openai_compatible", "model": "m", "base_url": "http://localhost:8000/v1"}
    )
    assert made == {"base_url": "http://localhost:8000/v1"}  # the SDK reads OPENAI_API_KEY itself

    monkeypatch.delenv("ASI_API_KEY")
    with pytest.raises(ConfigError, match="set ASI_API_KEY"):
        build_model({"provider": "asicloud", "model": "m"})


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"provider": "openai_compatible", "model": "m"}, r"model\.base_url is required"),
        (
            {"provider": "asicloud", "model": "m", "effort": "high"},
            "effort is not available with asicloud",
        ),
        ({"provider": "asicloud", "model": "m", "fallbacks": True}, "not available with asicloud"),
    ],
)
def test_openai_compatible_settings(raw: dict[str, Any], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        model_settings(raw)


def test_openai_compatible_embeddings() -> None:
    @dataclass
    class Embeddings:
        calls: list[dict[str, Any]] = field(default_factory=list)

        def create(self, **request: Any) -> Any:
            self.calls.append(request)
            data = [
                SimpleNamespace(index=i, embedding=[float(len(t)), 1.0])
                for i, t in enumerate(request["input"])
            ]
            return SimpleNamespace(data=list(reversed(data)))  # order restored by index

    embeddings = Embeddings()
    embedder = build_embedder(
        {"provider": "asicloud"}, client=SimpleNamespace(embeddings=embeddings)
    )
    assert isinstance(embedder, Embedder)
    assert embedder.model == "BAAI/bge-base-en-v1.5"
    assert embedder.embed(["ab", "abcd"]) == [[2.0, 1.0], [4.0, 1.0]]
    assert embeddings.calls == [{"model": "BAAI/bge-base-en-v1.5", "input": ["ab", "abcd"]}]
    with pytest.raises(ConfigError, match=r"embedder\.model is required"):
        build_embedder({"provider": "openai_compatible", "base_url": "http://x/v1"})
