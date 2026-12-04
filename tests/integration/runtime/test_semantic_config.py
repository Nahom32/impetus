"""Semantic interpretation through a configured agent: off by default, and when
enabled it interprets and matches."""

import json
from typing import Any

from impetus.core.lifecycle import GoalState
from impetus.events.sources.user import UserRequest
from impetus.runtime.build import build
from impetus.runtime.config import parse
from impetus.store.memory import MemoryGoalStore
from tests.factories import OBJ
from tests.fakes import FakeEmbedder, FakeModelClient

BASE: dict[str, Any] = {
    "objectives": [
        {
            "id": OBJ,
            "outcome": "compare explainers",
            "principal": "alice",
            "budget": {"gpu_hours": 10},
        }
    ],
    "skills": [{"name": "run_explainer", "description": "run one explainer"}],
}


def suggest(outcome: str) -> str:
    return json.dumps(
        {
            "findings": [
                {
                    "claim": f"the user wants {outcome}",
                    "confidence": 0.9,
                    "data": {
                        "proposal": {
                            "outcome": outcome,
                            "capability": "run_explainer",
                            "success_check": "results are in the table",
                            "cost": {"gpu_hours": 2},
                        }
                    },
                }
            ]
        }
    )


def ask(text: str, message_id: str) -> UserRequest:
    return UserRequest(principal="alice", text=text, objective_id=OBJ, message_id=message_id)


def test_the_default_configuration_runs_without_interpreters_or_model_calls() -> None:
    model = FakeModelClient.always(suggest("run GraphMask"))
    runtime = build(parse(BASE), store=MemoryGoalStore(), model=model)
    assert runtime.semantics.interpreters == []
    assert runtime.semantics.matcher is None
    assert runtime.built_providers == []

    steps = runtime.agent.handle(ask("please also run GraphMask", "m1"))
    assert [s.event.kind for s in steps] == ["user_request"]  # nothing interpreted
    assert model.calls == []


def test_enabled_interpretation_interprets_suggests_and_matches() -> None:
    model = FakeModelClient(
        reply=lambda prompt: suggest(
            "run explainer GraphMask" if "m1-text" in prompt else "evaluate the GraphMask explainer"
        )
    )
    embedder = FakeEmbedder(
        {"run explainer GraphMask": [1.0, 0.0], "evaluate the GraphMask explainer": [0.97, 0.03]}
    )
    config = parse(
        BASE
        | {
            "interpretation": {
                "enabled": True,
                "layers": ["model"],
                "suggestions": {"minimum_confidence": 0.6},
                "matcher": {"threshold": 0.9},
            }
        }
    )
    runtime = build(config, store=MemoryGoalStore(), model=model, embedder=embedder)

    first = runtime.agent.handle(ask("m1-text: add GraphMask to the comparison", "m1"))
    assert [s.event.kind for s in first] == ["user_request", "observation"]
    interpreted = first[1]
    assert interpreted.reason == f"observation about {OBJ}"
    assert interpreted.decision is not None
    [goal] = runtime.store.snapshot().goals.values()
    assert goal.target_outcome == "run explainer GraphMask"
    assert goal.state is GoalState.ACTIVE

    # A paraphrase from a later message joins the open goal instead of starting another.
    runtime.agent.handle(ask("m2-text: evaluate GraphMask too", "m2"))
    assert len(runtime.store.snapshot().goals) == 1
    assert len(model.calls) == 2
    assert OBJ in runtime.store.snapshot().objectives
    # The model's calls were charged to the objective.
    assert not runtime.store.snapshot().objective(OBJ).budget.spent.is_zero
