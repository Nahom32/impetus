"""Draw the Gaia2 pilot's scenarios, as ``docs/gaia2-pilot.md`` declares.

For each split: the scenario IDs, sorted; a fresh ``random.Random(seed)``; a
sample of ``smoke + pilot`` IDs, of which the first ``smoke`` are the smoke test
and the rest the pilot, so the two sets are disjoint. It reads only the file
names that ``prepare_split.py`` wrote (``<scenario_id>.json``), never the
scenarios::

    integrations/gaia2/.venv/bin/python integrations/gaia2/tools/select_scenarios.py \\
        --root local-gaia2 --config adaptability --config time
"""

import argparse
import json
import random
import sys
from pathlib import Path

SEED = 20261208
SMOKE = 5
PILOT = 20


def draw(
    ids: list[str], seed: int = SEED, smoke: int = SMOKE, pilot: int = PILOT
) -> dict[str, list[str]]:
    """The smoke-test and pilot scenarios drawn from ``ids``."""
    drawn = random.Random(seed).sample(sorted(ids), smoke + pilot)
    return {"smoke": drawn[:smoke], "pilot": drawn[smoke:]}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, required=True, help="folder written by prepare_split")
    parser.add_argument("--config", action="append", required=True)
    parser.add_argument("--split", default="validation")
    parser.add_argument("--json", type=Path, help="also write the draw to this file")
    args = parser.parse_args(argv)
    result = {}
    for config in args.config:
        ids = [p.stem for p in (args.root / config / args.split).glob("*.json")]
        result[config] = draw(ids)
        print(f"{config} ({len(ids)} scenarios):")
        for part in ("smoke", "pilot"):
            print(f"  {part}: {', '.join(result[config][part])}")
    if args.json is not None:
        args.json.write_text(json.dumps(result, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
