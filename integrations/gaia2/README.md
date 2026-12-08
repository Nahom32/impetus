# Gaia2 integration (in progress)

Tooling for testing impetus on Meta's Gaia2 benchmark, which runs on Meta's
Agents Research Environments (ARE). The adapter itself is not written yet; the
plan and what it rests on are in
[`docs/gaia2-compatibility.md`](../../docs/gaia2-compatibility.md) and
[`docs/gaia2-spike.md`](../../docs/gaia2-spike.md).

This folder has its own Python environment, separate from impetus's, because
ARE pins all its dependencies exactly. impetus's core needs none of them.

## The environment

```sh
python3.13 -m venv integrations/gaia2/.venv
integrations/gaia2/.venv/bin/python -m pip install \
    -c integrations/gaia2/constraints.txt \
    "meta-agents-research-environments==1.2.0"
```

`constraints.txt` holds every version in ARE's own lock file; without it, pip
resolves for a long time without finishing. The `.venv` folder is ignored by
git.

## Tools

Run them with the environment's Python, from the repository root.

- **`tools/prepare_split.py`** writes a Gaia2 split to local scenario files,
  laid out for ARE's local loader (`are-benchmark run -d`). It downloads each
  split once (set `HF_TOKEN` in `.env` for the first download), which avoids
  Hugging Face's rate limit and the stalls of ARE's streaming loader.

  ```sh
  integrations/gaia2/.venv/bin/python integrations/gaia2/tools/prepare_split.py \
      --config execution --out local-gaia2
  ```

- **`tools/count_notified.py`** counts which mid-task environment events ARE
  would notify the agent of, per split, from the files `prepare_split.py`
  writes. It reads only each event's type, app and method, never task text.

  ```sh
  integrations/gaia2/.venv/bin/python integrations/gaia2/tools/count_notified.py \
      --root local-gaia2 --config adaptability --config time
  ```

- **`tools/count_tokens.py`** runs one of ARE's tools and counts the tokens of
  every model call. ARE records zero tokens for the `local` model provider, so
  this is how runs are costed. Use `--executor_type thread` with
  `are-benchmark`, so all calls stay in the counted process.

  ```sh
  integrations/gaia2/.venv/bin/python integrations/gaia2/tools/count_tokens.py \
      --entry benchmark --totals tokens.json -- \
      run -d local-gaia2 --config execution --split validation --limit 1 \
      --num_runs 1 --executor_type thread -a default -mp local -m <model> ...
  ```
