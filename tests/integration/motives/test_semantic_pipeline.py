"""Free text to proposals: request → interpretation (model) → motive → matched, merged proposals."""

import json
from pathlib import Path
from typing import Any

import pytest

from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import GoalId
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import GoalStore
from impetus.core.records import Event, observed_evidence
from impetus.events.apply import EventProcessor
from impetus.events.sources.user import UserRequest
from impetus.motives.builtin.suggestions import SUGGESTION_TASK, ModelSuggestions
from impetus.motives.interpret.model import ModelInterpreter
from impetus.motives.matching import OutcomeMatcher
from impetus.motives.registry import MotiveRegistry, ProposalRound
from impetus.runtime.interpretation import InterpretationStage
from impetus.store.sqlite.store import SQLiteGoalStore
from tests.factories import NOW, OBJ, goal, seed
from tests.fakes import FakeEmbedder, FakeModelClient

OPEN_GOAL = "run explainer GraphMask"
PARAPHRASE = "evaluate the GraphMask explainer"
UNRELATED = "search for newer explainers"
EMBEDDER = FakeEmbedder({OPEN_GOAL: [1.0, 0.0], PARAPHRASE: [0.96, 0.04], UNRELATED: [0.0, 1.0]})


def suggestion(outcome: str, confidence: float = 0.9) -> dict[str, Any]:
    return {
        "claim": f"user wants to {outcome}",
        "refs": [],
        "confidence": confidence,
        "data": {
            "proposal": {
                "outcome": outcome,
                "capability": "run_explainer",
                "success_check": "results are in the comparison table",
                "cost": {"gpu_hours": 4},
            }
        },
    }


def reply(*outcomes: str) -> str:
    return json.dumps({"findings": [suggestion(o) for o in outcomes]})


class Pipeline:
    def __init__(self, store: GoalStore, clock: ManualClock, client: FakeModelClient) -> None:
        self.store = store
        self.processor = EventProcessor(store, clock)
        interpreter = ModelInterpreter(client, task=SUGGESTION_TASK, name="suggest")
        self.stage = InterpretationStage(store, self.processor, [interpreter])
        self.motives = MotiveRegistry(
            [ModelSuggestions()], matcher=OutcomeMatcher(EMBEDDER, threshold=0.9)
        )

    def request(self, text: str, message_id: str = "m1") -> list[tuple[Event, ProposalRound]]:
        raw = UserRequest(principal="ana", text=text, objective_id=OBJ, message_id=message_id)
        source = self.processor.ingest(raw).event
        rounds = []
        for recorded in self.stage.run(source).recorded:
            rounds.append(
                (recorded.event, self.motives.propose(recorded.event, self.store.snapshot()))
            )
        return rounds


@pytest.fixture
def client() -> FakeModelClient:
    return FakeModelClient.always(reply(PARAPHRASE, UNRELATED))


def test_paraphrase_joins_the_open_goal_and_unrelated_work_stays_separate(
    store: GoalStore, clock: ManualClock, client: FakeModelClient
) -> None:
    seed(store, goal("graphmask", GoalState.READY, target_outcome=OPEN_GOAL), reserved=Usage())
    [(_, round_)] = Pipeline(store, clock, client).request(
        "Please also try GraphMask, and look for newer ones"
    )

    assert round_.failures == ()
    matched, unrelated = round_.proposals
    assert matched.target_outcome == OPEN_GOAL
    assert matched.dedup_key == store.snapshot().goal(GoalId("graphmask")).dedup_key
    assert matched.evidence[-1].data["proposed"] == PARAPHRASE
    assert unrelated.target_outcome == UNRELATED
    assert matched.estimated_cost == Usage(gpu_hours=4)


def test_model_cost_is_charged_once(
    store: GoalStore, clock: ManualClock, client: FakeModelClient
) -> None:
    seed(store, reserved=Usage())
    pipeline = Pipeline(store, clock, client)
    pipeline.request("Please also try GraphMask")
    charged = store.snapshot().objective(OBJ).budget.spent
    assert charged == client.estimate(client.calls[0])
    assert charged["model_tokens"] > 0
    assert pipeline.request("Please also try GraphMask") == []  # redelivered: nothing new
    assert store.snapshot().objective(OBJ).budget.spent == charged


def test_replay_after_restart_makes_no_new_model_calls(
    tmp_path: Path, client: FakeModelClient
) -> None:
    path = tmp_path / "impetus.db"
    clock = ManualClock(NOW)
    with SQLiteGoalStore(path, clock=clock) as store:
        seed(store, reserved=Usage())
        assert len(Pipeline(store, clock, client).request("Please also try GraphMask")) == 1
    assert len(client.calls) == 1

    with SQLiteGoalStore(path, clock=clock) as store:
        pipeline = Pipeline(store, clock, client)
        raw = UserRequest(
            principal="ana", text="Please also try GraphMask", objective_id=OBJ, message_id="m1"
        )
        source = pipeline.processor.ingest(raw).event  # redelivered after the restart
        result = pipeline.stage.run(source)
        assert result.reused == ("suggest",)
        assert result.recorded == ()
        assert len(client.calls) == 1
        assert store.snapshot().objective(OBJ).budget.spent == client.estimate(client.calls[0])


def test_malformed_reply_is_rejected_but_recorded_and_charged(
    store: GoalStore, clock: ManualClock
) -> None:
    seed(store, reserved=Usage())
    client = FakeModelClient.always("I think the user wants GraphMask!")
    [(interpretation, round_)] = Pipeline(store, clock, client).request("Please also try GraphMask")

    assert round_.proposals == ()
    data = observed_evidence(interpretation).data
    assert data["findings"] == ()
    notes = data["notes"]
    assert isinstance(notes, tuple)
    assert notes[0].startswith("rejected malformed reply: not JSON")
    assert store.snapshot().objective(OBJ).budget.spent["model_tokens"] > 0


def test_low_confidence_suggestions_propose_nothing(store: GoalStore, clock: ManualClock) -> None:
    seed(store, reserved=Usage())
    unsure = json.dumps({"findings": [suggestion(UNRELATED, confidence=0.2)]})
    client = FakeModelClient.always(unsure)
    [(_, round_)] = Pipeline(store, clock, client).request("hmm, maybe more explainers?")
    assert round_.proposals == ()
