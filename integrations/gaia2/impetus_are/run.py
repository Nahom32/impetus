"""Run ARE's benchmark as system A (ARE alone) or B (with a controller).

Both systems run ARE's own ``default`` agent with the same settings. For B,
ARE's ``ARESimulationAgent`` constructor is wrapped, so every agent built during
the run gets the controller attached to its inner ReAct agent (``hook.attach``)
once construction is done (the constructor itself resets that agent's engine).
Nothing else differs, except one fix to ARE's judge that applies to both
(``read_verdicts_in_any_case``).
Every model call's tokens are counted (as ``tools/count_tokens.py`` does), and
for B, how often the controller chose each decision.

From the repository root, with the adapter's environment::

    integrations/gaia2/.venv/bin/python -m impetus_are.run --system B \\
        --controller continue --totals out/totals.json -- \\
        run -d local-gaia2 --config adaptability --split validation ...

(run with ``PYTHONPATH=integrations/gaia2``). Everything after ``--`` goes to
``are-benchmark``.
"""

import argparse
import json
import sys
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import litellm

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from count_tokens import Counter as TokenCounter

from impetus_are.controller import ImpetusController
from impetus_are.hook import AlwaysContinue, ControlledEngine, Controller, WaitOnce, attach

CONTROLLERS: dict[str, Callable[[], Controller]] = {
    "impetus": ImpetusController,
    "continue": AlwaysContinue,
    "wait-once": WaitOnce,  # for testing the wait path
}


def install(make_controller: Callable[[], Controller]) -> list[ControlledEngine]:
    """Wrap ARE's agent constructor so each agent built gets a fresh controller."""
    from are.simulation.agents.default_agent.are_simulation_main import ARESimulationAgent

    original = ARESimulationAgent.__init__
    engines: list[ControlledEngine] = []

    def with_controller(self: Any, *args: Any, **kwargs: Any) -> None:
        original(self, *args, **kwargs)
        engines.append(attach(self.react_agent, make_controller()))

    ARESimulationAgent.__init__ = with_controller  # type: ignore[method-assign]
    return engines


def read_verdicts_in_any_case() -> None:
    """Make ARE's judge read ``[[true]]`` as ``[[True]]``, for both systems alike.

    ARE's ``LLMChecker`` looks for its success and failure strings exactly
    (``[[True]]``, ``[[Success]]``), and an answer with neither counts as a
    rejection. Gemini 3.8 Flash, the declared judge, writes ``[[true]]``, so
    every email failed the signature and tone checks in the timing smoke test
    whatever the agent wrote (``docs/gaia2-timing-pilot.md``, Deviations).
    This changes how the judge's answer is read, not what the judge decides.
    """
    from are.simulation.validation.utils.llm_utils import LLMChecker

    def call(self: Any, user_prompt_args: dict[str, str]) -> bool | None:
        votes = []
        for _ in range(self.num_votes):
            response = self.judge(user_prompt_args)
            if response is None:
                continue
            text = response.lower()
            if self.success_str.lower() in text:
                votes.append(True)
            elif self.failure_str.lower() in text:
                votes.append(False)
        if not votes:
            return None
        return sum(votes) >= len(votes) / 2

    LLMChecker.__call__ = call  # type: ignore[method-assign]


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--system", choices=["A", "B"], required=True)
    parser.add_argument("--controller", choices=sorted(CONTROLLERS), default="impetus")
    parser.add_argument("--totals", type=Path, help="also write the totals to this JSON file")
    parser.add_argument(
        "are_args", nargs=argparse.REMAINDER, help="are-benchmark arguments, after --"
    )
    args = parser.parse_args(argv)
    are_args = args.are_args[1:] if args.are_args[:1] == ["--"] else args.are_args

    tokens = TokenCounter()
    litellm.completion = tokens.wrap(litellm.completion)  # before ARE imports it
    read_verdicts_in_any_case()
    engines = install(CONTROLLERS[args.controller]) if args.system == "B" else []
    from are.simulation.benchmark.cli import main as benchmark

    started = time.time()
    try:
        benchmark(args=are_args, standalone_mode=False)
    finally:
        decisions: Counter[str] = Counter()
        for engine in engines:
            decisions.update(engine.decisions)
        totals = tokens.totals | {
            "system": args.system,
            "controller": args.controller if args.system == "B" else None,
            "agents": len(engines),
            "decisions": dict(decisions),
            "wall_seconds": round(time.time() - started, 1),
        }
        print("TOTALS " + json.dumps(totals), flush=True)
        if args.totals is not None:
            args.totals.parent.mkdir(parents=True, exist_ok=True)
            args.totals.write_text(json.dumps(totals, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
