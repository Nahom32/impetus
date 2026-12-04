"""Level 1 with scripted models: an oracle that always reads correctly, and a
careless one, so the scoring and the plumbing are checked without live calls."""

import json
import re
from dataclasses import replace
from datetime import timedelta

from impetus.eval.llm.interpretation import (
    CASES,
    LAYERED,
    MODEL_ONLY,
    Case,
    InterpretationSuite,
    fingerprint,
    run_case,
    score_extraction,
)
from impetus.eval.scenario import Crash
from tests.fakes import FakeEmbedder, FakeModelClient


def oracle(prompt: str) -> str:
    """Replies with the gold findings of whichever case the prompt is about."""
    for case in CASES:
        if case.text in prompt:
            data = {field: values[0] for field, values in case.gold.items()}
            findings = [{"claim": case.text, "data": data, "confidence": 0.95}] if data else []
            return json.dumps({"findings": findings})
    return json.dumps({"findings": []})


def careless(prompt: str) -> str:
    """Finds a feature or explainer in every message, right or not."""
    match = re.search(r"(PGExplainer|dark mode)", prompt, re.IGNORECASE)
    value = match.group(1) if match else "something"
    field = "explainer" if "explainer" in prompt.lower() else "feature"
    return json.dumps({"findings": [{"claim": "found", "data": {field: value}, "confidence": 0.9}]})


EMBEDDER = FakeEmbedder({})


def by_name(name: str, variant: str) -> Case:
    [case] = [c for c in CASES if (c.name, c.variant) == (name, variant)]
    return case


def test_an_oracle_reads_every_case_and_agrees_with_every_twin() -> None:
    model = FakeModelClient(reply=oracle)
    results = InterpretationSuite(model_for=lambda c, s, n: model, setups=[MODEL_ONLY]).run()
    assert len(results) == len(CASES)
    for r in results:
        assert (r.extraction.precision, r.extraction.recall) == (1.0, 1.0), r.case
        assert r.agrees, (r.case.name, r.case.variant)
        assert r.model_calls == 2  # the opening request, then the case's message
    deferred = by_name("new explainer", "original")
    run = run_case(deferred, MODEL_ONLY, model=model)
    assert "extend_comparison needs user_approval" in run.activity.exclusions


def test_a_careless_reader_is_caught_by_both_measures() -> None:
    model = FakeModelClient(reply=careless)
    case = by_name("feature request", "misleading")  # dark mode already works
    run = run_case(case, MODEL_ONLY, model=model)
    extraction = score_extraction(case, run)
    assert (extraction.precision, extraction.false_positives) == (0.0, 1)
    assert fingerprint(run) != fingerprint(run_case(case, None))  # it filed a feature request


def test_the_layered_setup_lets_rules_answer_without_the_model() -> None:
    model = FakeModelClient(reply=oracle)
    split = by_name("run split", "original")
    run = run_case(split, LAYERED, model=model, embedder=EMBEDDER)
    assert score_extraction(split, run).recall == 1.0
    assert not [p for p in model.calls if split.text in p]  # the rule matched; no model call
    assert fingerprint(run) == fingerprint(run_case(split, None))

    noisy = by_name("feature request", "noisy")  # no rule, no close exemplar: the model reads it
    run_case(noisy, LAYERED, model=model, embedder=EMBEDDER)
    assert len([p for p in model.calls if noisy.text in p]) == 1


def test_an_interpretation_is_charged_once_across_a_restart() -> None:
    model = FakeModelClient(reply=oracle)
    case = by_name("feature request", "original")
    crashing = replace(case, base=replace(case.base, crashes=(Crash(timedelta(minutes=31)),)))
    run = run_case(crashing, MODEL_ONLY, model=model)
    assert len(model.calls) == len(set(model.calls)) == 2  # nothing interpreted twice
    charged = run.budget_spent.get("model_tokens", 0.0)
    assert charged == sum(model.estimate(p)["model_tokens"] for p in model.calls)
