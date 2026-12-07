"""Level 2 with scripted world models: a faithful one reproduces the scripted
results, and an unreliable one is caught as malformed or contradictory."""

import json
from collections.abc import Callable
from typing import Any

from impetus.eval.baseline import QueueBaseline
from impetus.eval.llm.report import ModelName, Results, raw, render
from impetus.eval.llm.world import (
    MAX_REASKS,
    WORLDS,
    ModelWorld,
    WorldScenario,
    WorldSuite,
    run_world,
)
from impetus.eval.metrics import measure
from impetus.eval.simulate import simulate
from impetus.eval.systems import ImpetusSystem
from tests.fakes import FakeModelClient


def world_reply(facts: str, outcome: str) -> dict[str, Any]:
    """What a world that follows its facts exactly would reply."""
    data: dict[str, Any] = {}
    if outcome.startswith("run explainer "):
        name = outcome.split()[2]
        mismatch = name == "B" and "B was evaluated on split-2" in facts
        data["eval_split"] = "split-2" if mismatch else "split-1"
    elif outcome == "reconcile eval_split across results":
        data = {"rerun": "B", "eval_split": "split-1"}
    elif outcome == "request diagnostic logs":
        data = {"logs": "logs/upload.log", "error": "OOM in uploader"}
    elif outcome == "search known issues":
        known = {"known_issue": "KB-17", "workaround": "split uploads under 2 GB"}
        data = known if "KB-17" in facts else {}
    elif outcome == "diagnose the problem from the logs":
        data = {"fix": "upgrade to 2.4"} if "upgrade to 2.4" in facts else {"reproduce": True}
    elif outcome == "reproduce the problem in a sandbox":
        data = {"fix": "upgrade to 2.4"}
    return {"succeeded": True, "summary": f"{outcome}: done", "data": data}


def faithful(prompt: str) -> str:
    facts = prompt.split("What is true in this world: ", 1)[1].split("\n\nThe job: ", 1)[0]
    outcome = prompt.split("The job: ", 1)[1].split(".\nFields for data", 1)[0]
    return json.dumps(world_reply(facts, outcome))


def test_a_faithful_world_reproduces_the_scripted_results() -> None:
    for world in WORLDS:
        model = FakeModelClient(reply=faithful)
        for system in ("impetus", "task queue"):
            simulated = run_world(world, system, model, 0)
            factory = ImpetusSystem if system == "impetus" else QueueBaseline
            scripted = measure(simulate(world.scenario, factory))
            assert (simulated.metrics.delivery, simulated.metrics.valid) == (
                scripted.delivery,
                scripted.valid,
            ), (world.scenario.name, system)
            assert simulated.metrics.calls == scripted.calls
            assert simulated.malformed == 0
            assert simulated.contradictions == ()


def test_both_systems_see_the_same_world_in_a_sample() -> None:
    model = FakeModelClient(reply=faithful)
    world = WORLDS[1]  # the worked example
    run_world(world, "impetus", model, 0)
    asked = len(model.calls)
    run_world(world, "task queue", model, 0)
    assert len(model.calls) > asked  # each job is asked about; a cassette makes repeats identical


def test_a_world_that_breaks_format_or_contradicts_itself_is_caught() -> None:
    replies = iter(["not json at all"])

    def unreliable(prompt: str) -> str:
        reply = next(replies, None)
        if reply is not None:
            return reply
        if "The job: rerun explainer" in prompt:
            return json.dumps(
                {"succeeded": True, "summary": "rerun", "data": {"eval_split": "split-9"}}
            )
        return faithful(prompt)

    simulated = ModelWorld(
        FakeModelClient(reply=unreliable), WORLDS[1].facts, WORLDS[1].scenario.script
    )
    spec = simulated("run explainer A")
    assert not spec.succeeds
    assert spec.claim is not None
    assert spec.claim.startswith("malformed world reply")
    assert simulated.malformed == [("run explainer A", "not json at all")]
    simulated("rerun explainer B on split-1")
    assert simulated.contradictions() == ["rerun explainer B on split-1: reported 'split-9'"]


def test_repeated_samples_are_summarised() -> None:
    level = WorldSuite(
        model_for=lambda world, sample: FakeModelClient(reply=faithful),
        worlds=[WorldScenario(WORLDS[0].scenario, WORLDS[0].facts)],
        samples=2,
    )
    runs = level.run()
    assert len(runs) == 4  # two samples, two systems
    summary = level.summary()
    impetus = summary[(WORLDS[0].scenario.name, "impetus")]
    assert (impetus["valid"].n, impetus["valid"].mean, impetus["valid"].stdev) == (2, 1.0, 0.0)


def test_a_world_that_contradicts_its_facts_is_caught() -> None:
    def wrong_split(prompt: str) -> str:
        if "The job: run explainer B" in prompt:
            return json.dumps(
                {"succeeded": True, "summary": "B done", "data": {"eval_split": "split-1"}}
            )
        return faithful(prompt)

    world = WORLDS[1]  # B really used split-2
    simulated = ModelWorld(
        FakeModelClient(reply=wrong_split), world.facts, world.scenario.script, world.splits
    )
    simulated("run explainer B")
    assert simulated.contradictions() == ["explainer B reported ['split-1']; the facts say split-2"]


def _stubborn_b(corrects: bool) -> Callable[[str], str]:
    """A world that reports B on split-1, as the recorded models did; if
    ``corrects``, it follows its facts once told what the reply contradicts."""

    def reply(prompt: str) -> str:
        if "The job: run explainer B" in prompt and not (
            corrects and "contradicts the facts" in prompt
        ):
            return json.dumps(
                {"succeeded": True, "summary": "B done", "data": {"eval_split": "split-1"}}
            )
        return faithful(prompt.split("\n\nYour reply: ", 1)[0])

    return reply


def test_a_world_is_not_re_asked_by_default() -> None:
    world = WORLDS[1]
    model = FakeModelClient(reply=_stubborn_b(corrects=True))
    simulated = ModelWorld(model, world.facts, world.scenario.script, world.splits)
    simulated("run explainer B")
    assert len(model.calls) == 1
    assert simulated.reasks == []


def test_a_re_asked_world_that_corrects_itself_plays_the_worked_example_as_scripted() -> None:
    world = WORLDS[1]  # the worked example: B really used split-2
    model = FakeModelClient(reply=_stubborn_b(corrects=True))
    run = run_world(world, "impetus", model, 0, reask=True)
    scripted = measure(simulate(world.scenario, ImpetusSystem))
    assert (run.metrics.delivery, run.metrics.valid, run.metrics.calls) == (
        scripted.delivery,
        scripted.valid,
        scripted.calls,
    )
    assert run.contradictions == ()
    assert run.reasks == 1
    [reasked] = [p for p in model.calls if "contradicts the facts" in p]
    assert "the facts say explainer B was evaluated on split-2, not split-1" in reasked


def test_a_world_that_will_not_agree_is_re_asked_twice_and_still_caught() -> None:
    world = WORLDS[1]
    model = FakeModelClient(reply=_stubborn_b(corrects=False))
    simulated = ModelWorld(model, world.facts, world.scenario.script, world.splits, reask=True)
    spec = simulated("run explainer B")
    assert spec.data == {"eval_split": "split-1"}  # the last reply is used
    assert len(model.calls) == 1 + MAX_REASKS
    assert len(simulated.reasks) == MAX_REASKS
    assert simulated.contradictions() == ["explainer B reported ['split-1']; the facts say split-2"]


def test_the_checked_world_report_counts_re_asks_and_deliveries() -> None:
    level = WorldSuite(
        model_for=lambda world, sample: FakeModelClient(reply=_stubborn_b(corrects=True)),
        worlds=[WORLDS[1]],
        reask=True,
    )
    level.run()
    result = Results(ModelName.parse("fake/fake-model-1"), world=level)
    report = render([result], {}, 1, world_checked=True)
    assert report.startswith("# LLM-based evaluation: Level 2 with the world re-asked")
    assert "| Re-asks |" in report
    assert "| Deliveries | impetus | task queue |" in report
    assert raw([result], world_checked=True)["fake/fake-model-1"]["world"][0]["reasks"] == 1
    assert "reasks" not in raw([result])["fake/fake-model-1"]["world"][0]
