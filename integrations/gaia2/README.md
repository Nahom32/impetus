# Gaia2 integration

The adapter that puts impetus in charge of *when* the agent of Meta's Agents
Research Environments (ARE) works, and the scripts to run the pre-registered
Gaia2 pilot: [`docs/gaia2-pilot.md`](../../docs/gaia2-pilot.md). The authors
have not run the pilot; this folder is everything needed to run it.
Background: [`docs/gaia2-compatibility.md`](../../docs/gaia2-compatibility.md)
and [`docs/gaia2-spike.md`](../../docs/gaia2-spike.md).

This folder has its own Python environment, separate from impetus's, because
ARE pins all its dependencies exactly. impetus's core needs none of them.

## How it works

ARE's own `default` agent runs both systems. For system B, `impetus_are/run.py`
attaches a controller to the agent's model engine (`impetus_are/hook.py`), so
before every step the controller decides: **continue** (the model is called as
usual), **wait** (no model call: the agent runs ARE's own
`SystemApp__wait_for_notification` instead), or **act** (one marked note is
added to the prompt). The controller sees only the agent's own logs.

The controller is impetus (`impetus_are/controller.py`). It reads the task with
the agent's model into a plan (events to wait for, a time not to act before),
and runs impetus's runtime with a Gaia2 domain pack (`impetus_are/pack.py`):
waits become external jobs that `impetus_are/host.py` finishes when a matching
notification arrives or the time comes (or gives up on after an hour of
simulated time), and the task becomes the agent's own work, dispatched when
nothing it depends on is still awaited.

## Running the pilot

From the repository root. Budget about 800 million tokens (roughly $150; see
the pre-registration's Budget section, including how a smaller budget may
stop early).

1. **The environment**, with impetus installed into it (its core has no
   dependencies, so ARE's pins are untouched):

   ```sh
   python3.13 -m venv integrations/gaia2/.venv
   integrations/gaia2/.venv/bin/python -m pip install \
       -c integrations/gaia2/constraints.txt \
       "meta-agents-research-environments==1.2.0" "pytest==8.3.4"
   integrations/gaia2/.venv/bin/python -m pip install --no-deps -e .
   ```

   `constraints.txt` holds every version in ARE's own lock file; without it,
   pip resolves for a long time without finishing.

2. **The scenarios**, written locally once (needs `HF_TOKEN`, a Hugging Face
   read token):

   ```sh
   for split in adaptability time; do
     integrations/gaia2/.venv/bin/python integrations/gaia2/tools/prepare_split.py \
         --config $split --out local-gaia2
   done
   ```

3. **Keys**: `OPENAI_API_KEY` set to an ASI:Cloud key (for MiniMax M3.1 Flash)
   and `GEMINI_API_KEY` (for Gemini 3.8 Flash, which is also the judge).

4. **Check the setup** for free: the adapter's tests (the end-to-end ones use
   ARE's mock model and need the execution split too: `--config execution`
   above):

   ```sh
   GAIA2_LOCAL=local-gaia2 PYTHONPATH=integrations/gaia2 \
       integrations/gaia2/.venv/bin/python -m pytest integrations/gaia2/tests
   ```

5. **The smoke test**, then **the pilot**, then **the report**:

   ```sh
   export PYTHONPATH=integrations/gaia2
   P=integrations/gaia2/.venv/bin/python
   $P -m impetus_are.pilot run --phase smoke --local local-gaia2 --out pilot-out
   $P -m impetus_are.pilot run --phase pilot --local local-gaia2 --out pilot-out
   $P -m impetus_are.pilot report --phase pilot --out pilot-out
   ```

   `run` takes the declared scenarios in drawn order, runs A and B back to back
   for each (alternating which goes first) with both models, redoes a run once
   if every model call failed, records each run in `pilot-out/<phase>/runs.jsonl`
   with ARE's outputs alongside, and stops at the token cap. It resumes where
   it left off. `report` writes `pilot-out/<phase>/report.md`: success rates,
   the paired difference with its 95% bootstrap interval, the token ratio, and
   the bar. Per the pre-registration, smoke-test results are reported but not
   counted, and any change after them is committed separately with its reason.

## The timing pilot

A much cheaper pre-registered test (about $7): eight small scenarios, each
testing one timing behaviour, run the same way. Protocol and commands:
[`docs/gaia2-timing-pilot.md`](../../docs/gaia2-timing-pilot.md#running-it).
`impetus_are.pilot`'s `timing-smoke` and `timing` phases run it; `report`
adds a per-scenario table, how often the agent ended its turn early, and an
exact sign-flip test.

## Tools

Run with the environment's Python, from the repository root.

- **`tools/prepare_split.py`** writes a Gaia2 split to local scenario files for
  ARE's local loader (`are-benchmark run -d`), downloading each split once at
  the pinned dataset revision.
- **`tools/build_timing.py`** writes the eight timing scenarios (draft; see
  [`docs/gaia2-timing.md`](../../docs/gaia2-timing.md)): small Gaia2-format
  scenarios on one Gaia2 universe, each testing one timing behaviour, for a
  test far cheaper than the pilot.
- **`tools/select_scenarios.py`** draws the pilot's scenarios (seed 20261208:
  5 for the smoke test, 20 for the pilot, per split), reading file names only.
- **`tools/count_notified.py`** counts which mid-task environment events ARE
  would notify the agent of, per split, reading only each event's type, app
  and method.
- **`tools/count_tokens.py`** runs one of ARE's tools and counts the tokens of
  every model call; ARE records zero tokens for the `local` model provider.
