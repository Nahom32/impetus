"""Run one of ARE's command-line tools and count the tokens of every model call.

ARE records zero tokens for the ``local`` model provider (its LiteLLM engine
doesn't pass the usage back), so this wraps ``litellm.completion`` before ARE
imports it and reads the usage from each response. Calls that raise (a ``400``,
a timeout) are counted separately. ARE itself is unchanged.

Run it with the adapter's environment, from the repository root::

    integrations/gaia2/.venv/bin/python integrations/gaia2/tools/count_tokens.py \\
        --entry benchmark --totals out/tokens.json -- \\
        run -d local-gaia2 --config execution --split validation --limit 1 \\
        --num_runs 1 --executor_type thread -a default -mp local -m ...

``--entry`` picks the tool: ``run`` for ``are-run`` (the default) or
``benchmark`` for ``are-benchmark``. Everything after ``--`` goes to that tool.
The totals are printed as one JSON line starting ``TOKENS`` and, with
``--totals``, written to a file.

Calls are counted only in this process: run ``are-benchmark`` with
``--executor_type thread``, since separate processes are out of reach.
"""

import argparse
import importlib
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

import litellm

ENTRIES = {"run": "are.simulation.main", "benchmark": "are.simulation.benchmark.cli"}
TOKEN_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens")


class Counter:
    """Token totals across threads."""

    def __init__(self) -> None:
        self.totals: dict[str, float] = {"calls": 0, "failed_calls": 0} | {
            field: 0 for field in TOKEN_FIELDS
        }
        self._lock = threading.Lock()

    def wrap(self, completion: Any) -> Any:
        def counted(*args: Any, **kwargs: Any) -> Any:
            try:
                response = completion(*args, **kwargs)
            except Exception:
                with self._lock:
                    self.totals["failed_calls"] += 1
                raise
            usage = getattr(response, "usage", None)
            with self._lock:
                self.totals["calls"] += 1
                for field in TOKEN_FIELDS:
                    self.totals[field] += getattr(usage, field, 0) or 0
            return response

        return counted


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--entry", choices=sorted(ENTRIES), default="run")
    parser.add_argument("--totals", type=Path, help="also write the totals to this JSON file")
    parser.add_argument("are_args", nargs=argparse.REMAINDER, help="arguments for ARE, after --")
    args = parser.parse_args(argv)
    are_args = args.are_args[1:] if args.are_args[:1] == ["--"] else args.are_args

    counter = Counter()
    litellm.completion = counter.wrap(litellm.completion)  # before ARE imports it
    entry = importlib.import_module(ENTRIES[args.entry]).main

    started = time.time()
    try:
        entry(args=are_args, standalone_mode=False)
    finally:
        totals = counter.totals | {"wall_seconds": round(time.time() - started, 1)}
        print("TOKENS " + json.dumps(totals), flush=True)
        if args.totals is not None:
            args.totals.parent.mkdir(parents=True, exist_ok=True)
            args.totals.write_text(json.dumps(totals, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
