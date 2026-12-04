"""A scripted stand-in for a live model, loadable as a provider factory.

It answers each kind of call (interpreting, simulating the world, planning,
judging) the way a careful model would, so the LLM evaluation's command can be
run end to end without live calls.
"""

from collections.abc import Mapping, Sequence
from typing import Any

from impetus.core.budget import Usage
from impetus.core.records import ModelReply
from tests.fakes import FakeEmbedder
from tests.integration.eval.test_llm_interpretation import oracle
from tests.integration.eval.test_llm_planner import fair_judge, planner
from tests.integration.eval.test_llm_world import faithful


class Scripted:
    provider = "scripted"

    def __init__(self, model: str) -> None:
        self.model = model

    def complete(self, prompt: str, *, system: str = "") -> ModelReply:
        if system.startswith("You interpret events"):
            text = oracle(prompt)
        elif system.startswith("You simulate the world"):
            text = faithful(prompt)
        elif system.startswith("You are an agent"):
            text = planner(prompt)
        else:
            text = fair_judge(prompt)
        return ModelReply(text=text, model=self.model, usage=self.estimate(prompt))

    def estimate(self, prompt: str, *, system: str = "") -> Usage:
        return Usage(model_tokens=len(prompt.split()))


def make(settings: Any) -> Scripted:
    return Scripted(settings.model)


def make_embedder(options: Mapping[str, Any]) -> FakeEmbedder:
    return FakeEmbedder({}, model=str(options.get("model", "scripted-embedder")))


__all__: Sequence[str] = ["Scripted", "make", "make_embedder"]
