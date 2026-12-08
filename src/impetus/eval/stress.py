"""The stress suite for graded selection (``docs/graded-selection.md``).

The held-out workflows are at a ceiling for the graded-versus-discrete
question: impetus is valid in all of them, durations are exact, and they were
written around its rules. This suite is generated to sit near the rules'
thresholds: several objectives competing for one agent, arriving at random,
with duration estimates that are wrong.

A scenario is generated deterministically from its seed, by these settings
(declared in the pre-registration):

- **pack**: ``editorial`` for even seeds, ``casework`` for odd seeds;
- **objectives**: 3 to 6, uniformly; each of a kind uniform over the pack's;
- **arrival**: the first at 0:00, the others uniform in [0:00, 6:00], rounded
  to 5 minutes;
- **priority**: 1 with probability 0.8, otherwise 2;
- **deadline**: arrival plus the kind's total estimated duration times a
  factor uniform in [1.2, 4.0], rounded to 5 minutes;
- **budget**: twice the kind's total estimated credits;
- **estimate errors**: per outcome, the actual duration is the estimate times
  1 +/- e, with e uniform in [0.1, 0.5] and the sign uniform; the agent sees
  only the estimates (the packs' own);
- **resume cost**: 15 minutes and 0.1 credits.

The estimates are the packs' costs, as ``eval.fresh`` and ``eval.third``
repeat them (tested to match), since nothing here may import a pack.
"""

import random
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from impetus.core.budget import Usage
from impetus.core.ids import ObjectiveId
from impetus.eval import fresh, third
from impetus.eval.scenario import START, Input, Scenario
from impetus.events.adapter import RawInput
from impetus.events.sources.user import UserRequest
from impetus.execution.simulated import JobSpec

PRIMARY_SEEDS = range(0, 300)
"""The seeds of the main run."""
HELD_BACK_SEEDS = range(1000, 1100)
"""Run only after the primary results are committed, to confirm them."""

MIN_OBJECTIVES, MAX_OBJECTIVES = 3, 6
LATEST_ARRIVAL = timedelta(hours=6)
ROUNDING = timedelta(minutes=5)
HIGH_PRIORITY_CHANCE = 0.2
DEADLINE_FACTOR = (1.2, 4.0)
BUDGET_FACTOR = 2.0
ERROR = (0.1, 0.5)
RESUME_LATENCY = timedelta(minutes=15)
RESUME_USAGE = Usage(credits=0.1)


@dataclass(frozen=True, slots=True)
class Pack:
    """A domain pack as the generator sees it: its kinds, each kind's steps in
    order, and each step's estimated duration and credits."""

    module: str
    steps: Mapping[str, tuple[str, ...]]
    estimates: Mapping[str, tuple[timedelta, float]]
    request: str
    """How a client asks for a piece, e.g. "please write the {kind}"."""

    def estimated(self, kind: str) -> tuple[timedelta, float]:
        """A kind's total estimated duration and credits."""
        work = [self.estimates[s] for s in self.steps[kind]]
        return sum((d for d, _ in work), timedelta(0)), sum(c for _, c in work)


EDITORIAL = Pack(
    module="impetus.domains.editorial",
    steps={
        "report": ("draft the report", "edit the report", "finalise the report"),
        "brief": ("draft the brief", "edit the brief", "finalise the brief"),
        "answer": ("write the answer",),
    },
    estimates=fresh.WORK,
    request="please write the {kind}",
)
CASEWORK = Pack(
    module="impetus.domains.casework",
    steps={
        "filing": (
            "research the filing",
            "draft the filing",
            "have the filing reviewed",
            "file the filing",
        ),
        "motion": ("draft the motion", "have the motion reviewed", "file the motion"),
        "letter": ("write the letter",),
    },
    estimates=third.WORK,
    request="please prepare the {kind}",
)


@dataclass(frozen=True, slots=True)
class Piece:
    """One generated objective."""

    objective: ObjectiveId
    kind: str
    arrival: timedelta
    deadline: timedelta
    priority: int
    budget: float

    @property
    def window(self) -> timedelta:
        return self.deadline - self.arrival


@dataclass(frozen=True, slots=True)
class Generated:
    """A generated scenario and the truth the evaluation measures against."""

    seed: int
    pack: Pack
    pieces: tuple[Piece, ...]
    actual: Mapping[str, timedelta]
    """Each outcome's actual duration; the agent sees ``pack.estimates``."""
    scenario: Scenario

    def actual_total(self, kind: str) -> timedelta:
        return sum((self.actual[s] for s in self.pack.steps[kind]), timedelta(0))

    @property
    def feasible_alone(self) -> frozenset[ObjectiveId]:
        """Objectives that could meet their deadlines alone, with actual durations."""
        return frozenset(p.objective for p in self.pieces if self.actual_total(p.kind) <= p.window)


def _rounded(span: timedelta) -> timedelta:
    return ROUNDING * round(span / ROUNDING)


def generate(seed: int) -> Generated:
    """The scenario for ``seed``: the same seed always gives the same scenario."""
    rng = random.Random(seed)
    pack = EDITORIAL if seed % 2 == 0 else CASEWORK
    kinds = sorted(pack.steps)
    count = rng.randint(MIN_OBJECTIVES, MAX_OBJECTIVES)
    pieces = []
    for i in range(count):
        kind = rng.choice(kinds)
        arrival = timedelta(0) if i == 0 else _rounded(LATEST_ARRIVAL * rng.random())
        duration, credits = pack.estimated(kind)
        factor = rng.uniform(*DEADLINE_FACTOR)
        priority = 2 if rng.random() < HIGH_PRIORITY_CHANCE else 1
        pieces.append(
            Piece(
                objective=ObjectiveId(f"obj_{i}_{kind}"),
                kind=kind,
                arrival=arrival,
                deadline=arrival + _rounded(duration * factor),
                priority=priority,
                budget=round(BUDGET_FACTOR * credits, 4),
            )
        )
    actual = {}
    for outcome in sorted(pack.estimates):
        error = rng.uniform(*ERROR) * rng.choice((-1, 1))
        actual[outcome] = pack.estimates[outcome][0] * (1 + error)
    return Generated(seed, pack, tuple(pieces), actual, _scenario(seed, pack, pieces, actual))


def _scenario(
    seed: int, pack: Pack, pieces: list[Piece], actual: Mapping[str, timedelta]
) -> Scenario:
    def script(outcome: str) -> JobSpec:
        if outcome not in actual:
            raise ValueError(f"no work scripted for {outcome!r}")
        credits = pack.estimates[outcome][1]
        return JobSpec(
            latency=actual[outcome], usage=Usage(credits=credits), claim=f"{outcome}: done"
        )

    objectives: list[Mapping[str, Any]] = [
        {
            "id": p.objective,
            "outcome": f"deliver the {p.kind}",
            "principal": "client",
            "scope": f"the {p.kind}",
            "priority": p.priority,
            "deadline": START + p.deadline,
            "budget": {"credits": p.budget},
        }
        for p in pieces
    ]
    return Scenario(
        name=f"stress {seed}",
        description=(
            f"{len(pieces)} objectives on the {pack.module.rsplit('.', 1)[-1]} pack (seed {seed})."
        ),
        config={"objectives": objectives, "domain": {"pack": pack.module}},
        script=script,
        inputs=tuple(_request(pack, p) for p in pieces),
        necessary=frozenset(s for p in pieces for s in pack.steps[p.kind]),
        resume_latency=RESUME_LATENCY,
        resume_usage=RESUME_USAGE,
    )


def _request(pack: Pack, piece: Piece) -> Input:
    def make(now: datetime) -> RawInput:
        return UserRequest(
            principal="client",
            text=pack.request.format(kind=piece.kind),
            objective_id=piece.objective,
            message_id=f"request-{piece.objective}",
        )

    return Input(piece.arrival, make)
