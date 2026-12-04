"""Language-model and embedder adapters, built only when a configuration needs one.

A ``[model]`` or ``[embedder]`` table names a provider. ``anthropic`` is built
in for models: it calls Claude through the official ``anthropic`` SDK, which is
an optional dependency (``pip install impetus[anthropic]``) imported only when
such a model is configured. Any other provider is given as ``module:attribute``
naming a factory that takes the table's options and returns a ``ModelClient``
or ``Embedder``; that is also how embedders are supplied, since there is no
built-in one.

Costs are reported in one resource (``unit``, ``model_tokens`` by default) so
they are charged to objectives alongside every other budgeted resource.
"""

import importlib
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from impetus.core.budget import Usage
from impetus.core.protocols import Embedder, ModelClient
from impetus.core.records import ModelReply
from impetus.runtime.config import ConfigError, Table
from impetus.runtime.domain import resolve

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ModelRefusedError(RuntimeError):
    """The model declined the request (``stop_reason == "refusal"``)."""


@dataclass(frozen=True, slots=True)
class ModelSettings:
    provider: str
    model: str
    unit: str = "model_tokens"
    max_tokens: int = 16000
    effort: str | None = None
    """``output_config.effort``; the model's default when unset."""
    fallbacks: bool = True
    """Ask the API to rerun a refused request on a fallback model it chooses."""
    options: Mapping[str, Any] | None = None


def model_settings(raw: Mapping[str, Any]) -> ModelSettings:
    t = Table(raw, "model")
    settings = ModelSettings(
        provider=t.text("provider", "anthropic"),
        model=t.text("model", DEFAULT_MODEL),
        unit=t.text("unit", "model_tokens"),
        max_tokens=t.integer("max_tokens", 16000, minimum=1),
        effort=t.text("effort", "") or None,
        fallbacks=t.flag("fallbacks", True),
        options=t.table("options").raw,
    )
    t.done()
    if settings.effort not in (None, "low", "medium", "high", "xhigh", "max"):
        raise ConfigError("model.effort must be low, medium, high, xhigh, or max")
    return settings


class AnthropicModelClient:
    """A ``ModelClient`` for Claude, through the Messages API.

    Thinking is left at the model's default (adaptive on current models) and
    depth is set with ``effort``. Refusals raise ``ModelRefusedError`` so the
    caller records a failure instead of reading an empty reply.
    """

    provider = "anthropic"

    def __init__(self, settings: ModelSettings, client: Any = None) -> None:
        self.model = settings.model
        self._settings = settings
        if client is None:
            try:
                anthropic = importlib.import_module("anthropic")
            except ImportError:
                raise ConfigError(
                    "the anthropic model provider needs the anthropic package:"
                    " pip install 'impetus[anthropic]'"
                ) from None
            client = anthropic.Anthropic(**dict(settings.options or {}))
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
        """A conservative estimate without calling the API: about four characters
        a token for the input, plus the most the reply may use."""
        tokens = math.ceil(len(system + prompt) / 4) + self._settings.max_tokens
        return Usage({self._settings.unit: tokens})


def build_model(raw: Mapping[str, Any], *, client: Any = None) -> ModelClient:
    settings = model_settings(raw)
    if settings.provider == "anthropic":
        return AnthropicModelClient(settings, client)
    made = resolve(settings.provider, group="impetus.models")(settings)
    if not isinstance(made, ModelClient):
        raise ConfigError(f"model provider {settings.provider!r} returned no ModelClient")
    return made


def build_embedder(raw: Mapping[str, Any]) -> Embedder:
    t = Table(raw, "embedder")
    provider = t.text("provider")
    options = {k: v for k, v in t.raw.items() if k != "provider"}
    made = resolve(provider, group="impetus.embedders")(options)
    if not isinstance(made, Embedder):
        raise ConfigError(f"embedder provider {provider!r} returned no Embedder")
    return made
