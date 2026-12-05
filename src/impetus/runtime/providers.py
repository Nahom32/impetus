"""Language-model and embedder adapters, built only when a configuration needs one.

A ``[model]`` or ``[embedder]`` table names a provider. Built in:

========== ============================================ =========================
provider   models                                       embeddings
========== ============================================ =========================
anthropic  Claude, through the official ``anthropic``   no
           SDK (``impetus[anthropic]``)
minimax    MiniMax, through its Anthropic-compatible    no (MiniMax publishes no
           endpoint and the same SDK                    embeddings API)
           (``impetus[minimax]``)
gemini     Gemini, through the ``google-genai`` SDK      yes
           (``impetus[gemini]``)
openai_    any OpenAI-compatible Chat Completions        no
compatible endpoint, through the ``openai`` SDK
           (``impetus[openai]``); set ``base_url``
asicloud   models hosted on ASI:Cloud (MiniMax M3 by        no
           default), through its OpenAI-compatible endpoint
           (``impetus[openai]``, ``ASI_API_KEY``)
========== ============================================ =========================

``openai_compatible`` has no default model: name it with ``model``, as the
host lists it (``GET /v1/models``). ``asicloud`` defaults to
``minimax/minimax-m3``; ASI:Cloud also lists ``minimax/minimax-m3.1-flash`` and
others, and the reply's ``model`` records which one actually served the request.

Each SDK is imported only when its provider is configured. Any other provider
is given as ``module:attribute`` naming a factory: for a model it takes the
``ModelSettings``, for an embedder the table's options.

Costs are reported in one resource (``unit``, ``model_tokens`` by default) so
they are charged to objectives alongside every other budgeted resource.
"""

import importlib
import math
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from impetus.core.budget import Usage
from impetus.core.protocols import Embedder, ModelClient
from impetus.core.records import ModelReply
from impetus.runtime.config import ConfigError, Table
from impetus.runtime.domain import resolve

FALLBACK_BETA = "server-side-fallback-2026-07-01"
MINIMAX_BASE_URL = "https://api.minimax.io/anthropic"
ASI_CLOUD_BASE_URL = "https://inference.asicloud.cudos.org/v1"


@dataclass(frozen=True, slots=True)
class Provider:
    """What a built-in model provider needs to know."""

    default_model: str | None
    """``None`` when the model must be named in the configuration."""
    package: str
    """The optional extra that installs its SDK."""
    efforts: frozenset[str]
    fallbacks: bool = False
    """Whether server-side refusal fallbacks are available (and on by default)."""
    api_key_env: str | None = None
    """Environment variable holding the key, if the SDK does not read one itself."""
    base_url: str | None = None


PROVIDERS: Mapping[str, Provider] = {
    "anthropic": Provider(
        default_model="claude-opus-5-5",
        package="anthropic",
        efforts=frozenset({"low", "medium", "high", "xhigh", "max"}),
        fallbacks=True,
    ),
    "minimax": Provider(
        default_model="MiniMax-M4",
        package="minimax",
        efforts=frozenset({"low", "medium", "high", "xhigh", "max"}),
        api_key_env="MINIMAX_API_KEY",
    ),
    "gemini": Provider(
        default_model="gemini-4-hydrogen",
        package="gemini",
        efforts=frozenset({"minimal", "low", "medium", "high", "xhigh"}),
    ),
    "openai_compatible": Provider(default_model=None, package="openai", efforts=frozenset()),
    "asicloud": Provider(
        default_model="minimax/minimax-m3",
        package="openai",
        efforts=frozenset(),
        api_key_env="ASI_API_KEY",
        base_url=ASI_CLOUD_BASE_URL,
    ),
}

DEFAULT_MODEL = "claude-opus-5-5"


class ModelRefusedError(RuntimeError):
    """The model declined the request, or its provider blocked it."""


@dataclass(frozen=True, slots=True)
class ModelSettings:
    provider: str
    model: str
    unit: str = "model_tokens"
    max_tokens: int = 16000
    effort: str | None = None
    """How hard the model thinks; the model's default when unset."""
    fallbacks: bool = False
    """Ask the API to rerun a refused request on a fallback model (Claude only)."""
    api_key_env: str | None = None
    base_url: str | None = None
    options: Mapping[str, Any] = field(default_factory=dict)
    """Passed to the SDK's client constructor."""


def model_settings(raw: Mapping[str, Any]) -> ModelSettings:
    t = Table(raw, "model")
    name = t.text("provider", "anthropic")
    provider = PROVIDERS.get(name)
    default_model = provider.default_model if provider else None
    if provider is not None and default_model is None and "model" not in t.raw:
        raise ConfigError(
            f"model.model is required for {name}: use the ID the host lists at GET /v1/models"
        )
    settings = ModelSettings(
        provider=name,
        model=t.text("model", default_model or ""),
        unit=t.text("unit", "model_tokens"),
        max_tokens=t.integer("max_tokens", 16000, minimum=1),
        effort=t.text("effort", "") or None,
        fallbacks=t.flag("fallbacks", provider.fallbacks if provider else False),
        api_key_env=t.text("api_key_env", "") or (provider.api_key_env if provider else None),
        base_url=t.text("base_url", "") or (provider.base_url if provider else None),
        options=t.table("options").raw,
    )
    t.done()
    if provider is not None:
        if settings.effort is not None and settings.effort not in provider.efforts:
            if not provider.efforts:
                raise ConfigError(f"model.effort is not available with {name}")
            allowed = ", ".join(sorted(provider.efforts))
            raise ConfigError(f"model.effort for {name} must be one of {allowed}")
        if name == "openai_compatible" and settings.base_url is None:
            raise ConfigError("model.base_url is required for openai_compatible")
        if settings.fallbacks and not provider.fallbacks:
            raise ConfigError(f"model.fallbacks is not available with {name}")
    return settings


def _sdk(module: str, extra: str) -> Any:
    try:
        return importlib.import_module(module)
    except ImportError:
        raise ConfigError(
            f"this provider needs the {module} package: pip install 'impetus[{extra}]'"
        ) from None


def _api_key(env: str | None) -> dict[str, str]:
    if env is None:
        return {}
    key = os.environ.get(env)
    if not key:
        raise ConfigError(f"set {env} to the provider's API key")
    return {"api_key": key}


# ------------------------------------------------------- Anthropic and MiniMax


class AnthropicModelClient:
    """A ``ModelClient`` over the Anthropic Messages API: Claude, or any provider
    with an Anthropic-compatible endpoint (MiniMax).

    Thinking is left at the model's default and depth is set with ``effort``.
    A refusal raises ``ModelRefusedError`` so the caller records a failure
    instead of reading an empty reply.
    """

    def __init__(self, settings: ModelSettings, client: Any = None) -> None:
        self.provider = settings.provider
        self.model = settings.model
        self._settings = settings
        if client is None:
            anthropic = _sdk("anthropic", PROVIDERS[settings.provider].package)
            options: dict[str, Any] = dict(settings.options)
            if settings.provider == "minimax":
                options.setdefault("base_url", MINIMAX_BASE_URL)
            options = _api_key(settings.api_key_env) | options
            client = anthropic.Anthropic(**options)
        self._client = client

    def complete(self, prompt: str, *, system: str = "") -> ModelReply:
        request: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self._settings.max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system:
            request["system"] = system
        if self._settings.effort:
            request["output_config"] = {"effort": self._settings.effort}
        if self._settings.fallbacks:
            response = self._client.beta.messages.create(
                **request, betas=[FALLBACK_BETA], fallbacks="default"
            )
        else:
            response = self._client.messages.create(**request)
        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            category = getattr(details, "category", None) if details else None
            raise ModelRefusedError(f"{self.model} declined the request ({category or 'refusal'})")
        text = "".join(block.text for block in response.content if block.type == "text")
        used = response.usage.input_tokens + response.usage.output_tokens
        return ModelReply(text=text, model=response.model, usage=Usage({self._settings.unit: used}))

    def estimate(self, prompt: str, *, system: str = "") -> Usage:
        return _estimate(self._settings, prompt, system)


def _estimate(settings: ModelSettings, prompt: str, system: str) -> Usage:
    """A conservative estimate without calling the API: about four characters a
    token for the input, plus the most the reply (thinking included) may use."""
    return Usage({settings.unit: math.ceil(len(system + prompt) / 4) + settings.max_tokens})


# ------------------------------------------------------- OpenAI-compatible

_THINKING = re.compile(r"^\s*<think>.*?</think>\s*", re.DOTALL)


class OpenAICompatibleModelClient:
    """A ``ModelClient`` over an OpenAI-compatible Chat Completions endpoint,
    such as ASI:Cloud's.

    Hosts that return a model's reasoning inline wrap it in ``<think>`` tags
    ahead of the answer; that block is removed so only the answer is kept. A
    ``content_filter`` finish raises ``ModelRefusedError``.
    """

    def __init__(self, settings: ModelSettings, client: Any = None) -> None:
        self.provider = settings.provider
        self.model = settings.model
        self._settings = settings
        if client is None:
            openai = _sdk("openai", "openai")
            options: dict[str, Any] = _api_key(settings.api_key_env) | dict(settings.options)
            if settings.base_url:
                options.setdefault("base_url", settings.base_url)
            client = openai.OpenAI(**options)
        self._client = client

    def complete(self, prompt: str, *, system: str = "") -> ModelReply:
        messages = [{"role": "system", "content": system}] if system else []
        messages.append({"role": "user", "content": prompt})
        response = self._client.chat.completions.create(
            model=self.model, messages=messages, max_tokens=self._settings.max_tokens
        )
        choice = response.choices[0]
        if choice.finish_reason == "content_filter":
            raise ModelRefusedError(f"{self.model} reply was withheld by a content filter")
        text = _THINKING.sub("", choice.message.content or "", count=1)
        usage = response.usage
        used = getattr(usage, "total_tokens", None) or (
            (getattr(usage, "prompt_tokens", 0) or 0)
            + (getattr(usage, "completion_tokens", 0) or 0)
        )
        model = getattr(response, "model", None) or self.model
        return ModelReply(text=text, model=model, usage=Usage({self._settings.unit: used}))

    def estimate(self, prompt: str, *, system: str = "") -> Usage:
        return _estimate(self._settings, prompt, system)


# ------------------------------------------------------------------- Gemini

_GEMINI_BLOCKED = frozenset(
    {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION", "MODEL_ARMOR"}
)


def _name(value: object) -> str:
    """An SDK enum's name, or the string itself."""
    return str(getattr(value, "value", value) or "")


GEMINI_HTTP_OPTIONS: Mapping[str, Any] = {"timeout": 180_000, "retry_options": {"attempts": 4}}
"""What a Gemini client uses unless its options give ``http_options``: a request
that has not answered in three minutes is abandoned, and timeouts, dropped
connections, and rate limiting are retried (four attempts, with backoff). The
SDK's own default is no timeout and no retries, so one stalled request could
block a run indefinitely."""


def _gemini_client(api_key_env: str | None, options: Mapping[str, Any]) -> Any:
    genai = _sdk("google.genai", "gemini")
    return genai.Client(
        **({"http_options": dict(GEMINI_HTTP_OPTIONS)} | _api_key(api_key_env) | dict(options))
    )


class GeminiModelClient:
    """A ``ModelClient`` for Gemini through ``client.models.generate_content``.

    ``effort`` sets the thinking level. A blocked prompt, or a reply stopped
    for safety, raises ``ModelRefusedError``. Thinking tokens are charged with
    the rest of the reply.
    """

    provider = "gemini"

    def __init__(self, settings: ModelSettings, client: Any = None, types: Any = None) -> None:
        self.model = settings.model
        self._settings = settings
        if client is None:
            client = _gemini_client(settings.api_key_env, settings.options)
        self._client = client
        self._types = types if types is not None else _sdk("google.genai.types", "gemini")

    def complete(self, prompt: str, *, system: str = "") -> ModelReply:
        t = self._types
        config: dict[str, Any] = {"max_output_tokens": self._settings.max_tokens}
        if system:
            config["system_instruction"] = system
        if self._settings.effort:
            config["thinking_config"] = t.ThinkingConfig(
                thinking_level=self._settings.effort.upper()
            )
        response = self._client.models.generate_content(
            model=self.model, contents=prompt, config=t.GenerateContentConfig(**config)
        )
        feedback = getattr(response, "prompt_feedback", None)
        blocked = _name(getattr(feedback, "block_reason", None))
        if blocked and blocked != "BLOCKED_REASON_UNSPECIFIED":
            raise ModelRefusedError(f"{self.model} blocked the prompt ({blocked})")
        candidates = getattr(response, "candidates", None) or []
        finish = _name(getattr(candidates[0], "finish_reason", None)) if candidates else ""
        if finish in _GEMINI_BLOCKED:
            raise ModelRefusedError(f"{self.model} stopped the reply ({finish})")
        meta = getattr(response, "usage_metadata", None)
        used = getattr(meta, "total_token_count", None) or sum(
            getattr(meta, name, None) or 0
            for name in ("prompt_token_count", "candidates_token_count", "thoughts_token_count")
        )
        model = getattr(response, "model_version", None) or self.model
        return ModelReply(
            text=response.text or "", model=model, usage=Usage({self._settings.unit: used})
        )

    def estimate(self, prompt: str, *, system: str = "") -> Usage:
        return _estimate(self._settings, prompt, system)


class GeminiEmbedder:
    """An ``Embedder`` over ``client.models.embed_content``.

    Each text is embedded with its own request, because newer embedding models
    combine a list of inputs into one vector.
    """

    def __init__(self, options: Mapping[str, Any], client: Any = None, types: Any = None) -> None:
        t = Table(options, "embedder")
        self.model = t.text("model", "gemini-embedding-2")
        self._dimensions = t.integer("dimensions", 0, minimum=0) or None
        env = t.text("api_key_env", "") or None
        client_options = t.table("options").raw
        t.done()
        if client is None:
            client = _gemini_client(env, client_options)
        self._client = client
        self._types = types if types is not None else _sdk("google.genai.types", "gemini")

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        config = (
            None
            if self._dimensions is None
            else self._types.EmbedContentConfig(output_dimensionality=self._dimensions)
        )
        vectors = []
        for text in texts:
            result = self._client.models.embed_content(
                model=self.model, contents=text, config=config
            )
            vectors.append(list(result.embeddings[0].values))
        return vectors


class OpenAICompatibleEmbedder:
    """An ``Embedder`` over an OpenAI-compatible ``/v1/embeddings`` endpoint,
    such as ASI:Cloud's (``asicloud``, which defaults to BAAI/bge-base-en-v1.5)."""

    def __init__(self, provider: str, options: Mapping[str, Any], client: Any = None) -> None:
        t = Table(options, "embedder")
        preset = PROVIDERS.get(provider)
        default_model = "BAAI/bge-base-en-v1.5" if provider == "asicloud" else None
        if default_model is None and "model" not in t.raw:
            raise ConfigError(f"embedder.model is required for {provider}")
        self.model = t.text("model", default_model or "")
        base_url = t.text("base_url", "") or (preset.base_url if preset else None)
        env = t.text("api_key_env", "") or (preset.api_key_env if preset else None)
        client_options = t.table("options").raw
        t.done()
        if provider == "openai_compatible" and base_url is None:
            raise ConfigError("embedder.base_url is required for openai_compatible")
        if client is None:
            openai = _sdk("openai", "openai")
            made: dict[str, Any] = _api_key(env) | dict(client_options)
            if base_url:
                made.setdefault("base_url", base_url)
            client = openai.OpenAI(**made)
        self._client = client

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        response = self._client.embeddings.create(model=self.model, input=list(texts))
        ordered = sorted(response.data, key=lambda d: getattr(d, "index", 0))
        return [list(d.embedding) for d in ordered]


# --------------------------------------------------------------- factories


def build_model(raw: Mapping[str, Any], *, client: Any = None, types: Any = None) -> ModelClient:
    settings = model_settings(raw)
    match settings.provider:
        case "anthropic" | "minimax":
            return AnthropicModelClient(settings, client)
        case "gemini":
            return GeminiModelClient(settings, client, types)
        case "openai_compatible" | "asicloud":
            return OpenAICompatibleModelClient(settings, client)
    made = resolve(settings.provider, group="impetus.models")(settings)
    if not isinstance(made, ModelClient):
        raise ConfigError(f"model provider {settings.provider!r} returned no ModelClient")
    return made


def build_embedder(raw: Mapping[str, Any], *, client: Any = None, types: Any = None) -> Embedder:
    t = Table(raw, "embedder")
    provider = t.text("provider")
    options = {k: v for k, v in t.raw.items() if k != "provider"}
    if provider == "gemini":
        return GeminiEmbedder(options, client, types)
    if provider in ("openai_compatible", "asicloud"):
        return OpenAICompatibleEmbedder(provider, options, client)
    if provider in PROVIDERS:
        raise ConfigError(f"{provider} has no embeddings API; use gemini or a factory")
    made = resolve(provider, group="impetus.embedders")(options)
    if not isinstance(made, Embedder):
        raise ConfigError(f"embedder provider {provider!r} returned no Embedder")
    return made
