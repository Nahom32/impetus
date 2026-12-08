"""Write a Gaia2 split to local scenario files, for ARE's local loader.

ARE's Hugging Face loader streams the dataset on every run, which is slow,
rate-limited without a token, and stalled repeatedly in the spike
(``docs/gaia2-spike.md``). This downloads a split's Parquet file once (or uses
the copy already in the Hugging Face cache) and writes one JSON file per
scenario, laid out as ARE's ``-d`` loader expects::

    <out>/<config>/<split>/<scenario_id>.json

It reads only each record's ``scenario_id`` and ``data`` and prints counts,
never the tasks. Run it with the adapter's environment, with ``HF_TOKEN`` set
for the first download::

    integrations/gaia2/.venv/bin/python integrations/gaia2/tools/prepare_split.py \\
        --config execution --out local-gaia2

then point ARE at it::

    are-benchmark run -d local-gaia2 --config execution --split validation ...
"""

import argparse
import sys
from pathlib import Path

import pyarrow.parquet as pq
from huggingface_hub import hf_hub_download

DATASET = "meta-agents-research-environments/gaia2"
REVISION = "78ea3bdbdeec2bdcd6afa5420915d8a22f23ed99"
"""The dataset revision the spike used; pinned so every run reads the same scenarios."""


def parquet_path(config: str, split: str, revision: str) -> Path:
    """The split's Parquet file, downloaded once into the Hugging Face cache."""
    name = f"{config}/{split}-00000-of-00001.parquet"
    return Path(hf_hub_download(DATASET, name, repo_type="dataset", revision=revision))


def write_split(config: str, split: str, out: Path, revision: str = REVISION) -> int:
    """Write every scenario of the split to ``out``; return how many."""
    table = pq.read_table(parquet_path(config, split, revision), columns=["scenario_id", "data"])
    target = out / config / split
    target.mkdir(parents=True, exist_ok=True)
    count = 0
    for row in table.to_pylist():
        (target / f"{row['scenario_id']}.json").write_text(row["data"])
        count += 1
    return count


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", required=True, help="e.g. execution, adaptability, time, mini")
    parser.add_argument("--split", default="validation")
    parser.add_argument("--out", type=Path, required=True, help="folder to write scenarios into")
    parser.add_argument("--revision", default=REVISION)
    args = parser.parse_args(argv)
    count = write_split(args.config, args.split, args.out, args.revision)
    print(f"wrote {count} scenarios to {args.out / args.config / args.split}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
