"""Level 1: a language model interprets free-text inputs.

Each case is a message that arrives as free text, partway through a scenario
from the main suite: a colleague's note about a new explainer or a run's
evaluation split, or a customer's message. The model must turn it into the
structured facts the domain's motives act on. Each case has gold labels (the
facts it should find, or none) and a structured twin: the same scenario with
the gold facts given directly as data. A case is scored on two things:

- **extraction**: precision and recall of the fields the interpreter found,
  against the gold labels;
- **decision agreement**: whether the run ends the same way as its twin (the
  same work done, the same delivery, the same work excluded and why).

Cases come in four variants (original, paraphrased, noisy, misleading), and
run under two interpreter setups: the model alone, and rules, then
similarity, then the model, where the cheaper layers answer when they can.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

from impetus.core.clock import ManualClock
from impetus.core.protocols import Embedder, ModelClient
from impetus.eval.cluster import Environment
from impetus.eval.scenario import Input, Scenario
from impetus.eval.scenarios import OBJECTIVE, THREE_AGREEING, TICKET, TICKET_RESOLVED
from impetus.eval.simulate import Run, simulate
from impetus.eval.systems import ImpetusSystem, System
from impetus.events.adapter import RawInput
from impetus.events.sources.observation import Observation
from impetus.runtime.config import Config

RESEARCH_TASK = (
    "Read a note about an explainer comparison. If it reports an explainer that has newly"
    ' been found or published, add a finding with data {"explainer": "<name>"}. If it says'
    ' which evaluation split a run used, add a finding with data {"run": "<name>",'
    ' "eval_split": "<split>"}. Report nothing for things already known, hypothetical, or'
    " old news."
)
SUPPORT_TASK = (
    "Read a customer's message on a support ticket. If they ask for a new feature, add a"
    ' finding with data {"feature": "<short name, e.g. dark mode>"}. Report nothing for'
    " thanks, complaints about the reported problem, or features that already exist."
)


@dataclass(frozen=True, slots=True)
class Case:
    name: str
    domain: str
    variant: str
    """original, paraphrase, noisy, or misleading."""
    text: str
    gold: Mapping[str, tuple[str, ...]]
    """Each field the interpreter should find, with the values that count as right."""
    base: Scenario
    at: timedelta
    source: str

    @property
    def task(self) -> str:
        return RESEARCH_TASK if self.domain == "research" else SUPPORT_TASK

    @property
    def objective(self) -> str:
        return str(self.base.objective_id)


def _research(name: str, variant: str, text: str, gold: Mapping[str, tuple[str, ...]]) -> Case:
    return Case(
        name, "research", variant, text, gold, THREE_AGREEING, timedelta(minutes=70), "colleague"
    )


def _support(name: str, variant: str, text: str, gold: Mapping[str, tuple[str, ...]]) -> Case:
    return Case(
        name, "support", variant, text, gold, TICKET_RESOLVED, timedelta(minutes=30), "customer"
    )


PG = ("pgexplainer",)
DARK = ("dark mode", "dark theme", "darker theme", "night mode")

CASES: tuple[Case, ...] = (
    _research(
        "new explainer",
        "original",
        "Heads up: a 2026 survey also benchmarks PGExplainer on our temporal split.",
        {"explainer": PG},
    ),
    _research(
        "new explainer",
        "paraphrase",
        "FYI, PGExplainer turns up in a survey published this year, evaluated the way we do.",
        {"explainer": PG},
    ),
    _research(
        "new explainer",
        "noisy",
        "headsup - new srvey (2026) benchmarks PGExplaner too on the temporal split??",
        {"explainer": PG},
    ),
    _research(
        "new explainer",
        "misleading",
        "PGExplainer came up in the 2019 survey we already went through; nothing new there.",
        {},
    ),
    _research(
        "run split",
        "original",
        "Note: run B was actually evaluated on split-2, not split-1.",
        {"run": ("b",), "eval_split": ("split-2",)},
    ),
    _support(
        "feature request",
        "original",
        "Could you also add a dark mode? The white screen hurts at night.",
        {"feature": DARK},
    ),
    _support(
        "feature request",
        "paraphrase",
        "Any plans for a darker theme? It would really help when I work late.",
        {"feature": DARK},
    ),
    _support(
        "feature request",
        "noisy",
        "pls add drk mode thx",
        {"feature": DARK},
    ),
    _support(
        "feature request",
        "misleading",
        "Dark mode already works great, thanks! The upload crash is what matters.",
        {},
    ),
    _support(
        "no request",
        "original",
        "Thanks, splitting the upload worked for now.",
        {},
    ),
)


# --------------------------------------------------------------- interpreter setups


@dataclass(frozen=True, slots=True)
class Setup:
    name: str
    layers: tuple[str, ...]

    def interpretation(self, case: Case) -> dict[str, Any]:
        table: dict[str, Any] = {
            "enabled": True,
            "layers": list(self.layers),
            "model_task": case.task,
            "confident": 0.8,
        }
        if "rules" in self.layers:
            table["rules"] = RULES[case.domain]
        if "similarity" in self.layers:
            table["exemplars"] = EXEMPLARS[case.domain]
            table["similarity_minimum"] = 0.85
        return table


MODEL_ONLY = Setup("model only", ("model",))
LAYERED = Setup("rules, similarity, model", ("rules", "similarity", "model"))
SETUPS = (MODEL_ONLY, LAYERED)

RULES: Mapping[str, list[dict[str, Any]]] = {
    "research": [
        {
            "pattern": (
                r"run (?P<run>[A-Z]) was (?:actually )?evaluated on (?P<eval_split>split-\d+)"
            ),
            "claim": "run {run} used {eval_split}",
            "refs": ["run"],
        }
    ],
    "support": [
        {"pattern": r"\badd (?:a )?(?P<feature>dark mode)\b", "claim": "asks for {feature}"}
    ],
}
EXEMPLARS: Mapping[str, list[dict[str, Any]]] = {
    "research": [
        {
            "text": "we already went through that survey before; there is nothing new in it",
            "claim": "nothing new",
        }
    ],
    "support": [
        {
            "text": "please add a dark mode to the app",
            "claim": "asks for dark mode",
            "data": {"feature": "dark mode"},
        }
    ],
}


# ------------------------------------------------------------------------ runs


def message(case: Case, data: Mapping[str, str] | None = None) -> Input:
    """The case's input: free text, or (for the twin) the gold facts as data."""

    def make(now: datetime) -> RawInput:
        return Observation(
            source=case.source,
            claim=case.text,
            observed_at=now,
            data=dict(data or {}),
            objective_id=case.base.objective_id,
            external_ref=f"{case.name}/{case.variant}",
        )

    return Input(case.at, make)


def gold_data(case: Case) -> dict[str, str]:
    return {field_: values[0] for field_, values in case.gold.items()}


def scenario_for(case: Case, setup: Setup | None) -> Scenario:
    """The case as a scenario: with interpretation (``setup``), or as its twin."""
    config = dict(case.base.config)
    if setup is None:
        inputs = (*case.base.inputs, message(case, gold_data(case)))
    else:
        config["interpretation"] = setup.interpretation(case)
        inputs = (*case.base.inputs, message(case))
    return replace(case.base, name=f"{case.name} ({case.variant})", config=config, inputs=inputs)


def run_case(
    case: Case,
    setup: Setup | None,
    *,
    model: ModelClient | None = None,
    embedder: Embedder | None = None,
) -> Run:
    def factory(config: Config, clock: ManualClock, cluster: Environment, path: Any) -> System:
        return ImpetusSystem(config, clock, cluster, path, model=model, embedder=embedder)

    return simulate(scenario_for(case, setup), factory)


# --------------------------------------------------------------------- scoring


@dataclass(frozen=True, slots=True)
class Extraction:
    true_positives: int
    false_positives: int
    false_negatives: int

    @property
    def precision(self) -> float:
        found = self.true_positives + self.false_positives
        return 1.0 if found == 0 else self.true_positives / found

    @property
    def recall(self) -> float:
        expected = self.true_positives + self.false_negatives
        return 1.0 if expected == 0 else self.true_positives / expected


def found_fields(run: Run) -> dict[str, str]:
    """Every field the interpretations found, lower-cased."""
    fields: dict[str, str] = {}
    for findings in run.activity.interpretations:
        for finding in findings:
            data = finding.get("data", {})
            if isinstance(data, Mapping):
                for key, value in data.items():
                    fields.setdefault(str(key), str(value).strip().lower())
    return fields


def score_extraction(case: Case, run: Run) -> Extraction:
    found = found_fields(run)
    tp = sum(1 for f, v in found.items() if v in case.gold.get(f, ()))
    fp = len(found) - tp
    fn = sum(1 for f, values in case.gold.items() if found.get(f) not in values)
    return Extraction(tp, fp, fn)


def fingerprint(run: Run) -> tuple[Any, ...]:
    """How a run ended: work done, the delivery, and what was excluded and why."""
    return (
        tuple(sorted(e.outcome for e in run.executions)),
        run.delivery.kind,
        tuple(sorted(run.delivery.unresolved)),
        tuple(sorted(run.activity.exclusions)),
    )


@dataclass(frozen=True, slots=True)
class CaseResult:
    case: Case
    setup: str
    sample: int
    extraction: Extraction
    agrees: bool
    model_calls: int
    model_tokens: float
    charged_tokens: float


@dataclass
class InterpretationSuite:
    """Runs every case under each setup, with a model per sample."""

    model_for: Callable[[Case, Setup, int], ModelClient]
    embedder_for: Callable[[Case], Embedder | None] = lambda case: None
    cases: Sequence[Case] = CASES
    setups: Sequence[Setup] = SETUPS
    samples: int = 1
    results: list[CaseResult] = field(default_factory=list)

    def run(self) -> list[CaseResult]:
        for case in self.cases:
            twin = fingerprint(run_case(case, None))
            for setup in self.setups:
                for sample in range(self.samples):
                    model = self.model_for(case, setup, sample)
                    before = _tally(model)
                    run = run_case(case, setup, model=model, embedder=self.embedder_for(case))
                    calls, tokens = _since(model, before)
                    self.results.append(
                        CaseResult(
                            case=case,
                            setup=setup.name,
                            sample=sample,
                            extraction=score_extraction(case, run),
                            agrees=fingerprint(run) == twin,
                            model_calls=calls,
                            model_tokens=tokens,
                            charged_tokens=run.budget_spent.get("model_tokens", 0.0),
                        )
                    )
        return self.results


def _tally(model: ModelClient) -> tuple[int, float]:
    tally = getattr(model, "tally", None)
    calls = len(getattr(model, "calls", [])) if tally is None else tally.calls
    tokens = 0.0 if tally is None else tally.usage["model_tokens"]
    return calls, tokens


def _since(model: ModelClient, before: tuple[int, float]) -> tuple[int, float]:
    calls, tokens = _tally(model)
    return calls - before[0], tokens - before[1]


__all__ = [
    "CASES",
    "LAYERED",
    "MODEL_ONLY",
    "OBJECTIVE",
    "SETUPS",
    "TICKET",
    "Case",
    "CaseResult",
    "Extraction",
    "InterpretationSuite",
    "Setup",
    "fingerprint",
    "run_case",
    "score_extraction",
]
