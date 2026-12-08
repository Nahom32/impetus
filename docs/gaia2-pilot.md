# Gaia2 pilot: does impetus help an agent wait and act on time?

A pre-registered test (Part 3: external validity). Committed **before** the
adapter is written and before anything is measured; any later change is made in
a separate commit that says why. Built on
[`gaia2-compatibility.md`](gaia2-compatibility.md) and
[`gaia2-spike.md`](gaia2-spike.md).

> **Status: draft.** Three decisions, marked **[DECISION]** below, are open:
> the budget, the models and the judge. The document becomes binding in the
> commit that fills them in, which must come before the adapter is written.

## Question and aim

Every evaluation of impetus so far was built by its authors, around its rules.
Gaia2 is Meta's benchmark for assistant agents in simulated apps (email,
messaging, calendar, shopping, rides), where the world keeps changing while the
agent works, and where some tasks must be done at the right time. It was not
built for impetus.

**Question**: does putting impetus in charge of *when* ARE's agent works (when
to wait for an event, when to resume, when to act at a time) raise its success
on Gaia2's adaptability and time scenarios?

The spike gave a reason to expect it can. On a tutorial task that depends on an
email arriving later, the model that waited for the email passed and the one
that didn't failed. impetus waits on specific events and timers by design; the
agent, left to itself, sometimes does not.

The two splits test different things
([notified methods](gaia2-spike.md#notified-methods-on-the-pilots-splits)):

- **Adaptability** (H1): the world changes and the agent is told. 370 of 380
  environment events are notified at ARE's default level. The question is
  whether impetus's decisions on those notifications (wait, resume, switch)
  beat the agent's own.
- **Time** (H2): the agent must act or check at the right moment. Only 355 of
  490 events are notified; 29 scenarios change the world only silently and 23
  not at all. The question is whether impetus's timers and deadlines prompt the
  agent at the right moments.

## Hypotheses

- **H1 (adaptability)**: with impetus, ARE's agent succeeds on more scenario
  runs than without it, with the same model.
- **H2 (time)**: likewise on the time split.
- **No-harm**: with impetus, the agent does not succeed on fewer runs in
  either split by more than the margin in [The bar](#the-bar), and costs no
  more than 1.5 times as many tokens.

## Systems

Both systems run ARE 1.2.0's default agent, with the same model, prompts,
tools, step limits and settings. Only the second has impetus.

- **A, ARE alone**: ARE's default agent, unchanged.
- **B, ARE with impetus**: the same agent, with impetus in a pre-step hook
  (`conditional_pre_steps`), after ARE's own notification pull. Before each
  step, impetus sees what the agent has just been told and decides one of:
  - **continue**: the step runs as it would without impetus;
  - **wait**: the step is held until a named event or a timer impetus set,
    instead of the agent spending steps or acting early;
  - **resume or act**: the agent is prompted, with one short status note added
    to its next prompt, saying what impetus is waiting for, what has arrived,
    and what is due.

What impetus may see is limited to what the agent sees: the user's task,
notifications delivered by ARE's notification system, and the agent's own
tool results. It never sees the scenario file, its reference actions, hints,
tags or metadata. A test in the adapter checks this.

impetus uses the same model as the agent, for reading the task and
notifications into objectives and events (its interpretation layer); those
calls are counted in B's tokens.

## Scenarios

- **Source**: Gaia2 at dataset revision
  `78ea3bdbdeec2bdcd6afa5420915d8a22f23ed99`, the `adaptability` and `time`
  configs, `validation` split (160 scenarios each), written to local files with
  `integrations/gaia2/tools/prepare_split.py`.
- **Selection**: for each split, scenario IDs sorted, then drawn with
  `random.Random(20261208).sample`: first **5** for the smoke test, then
  **N** for the pilot, disjoint from the smoke set. N per split is set by
  the budget, **[DECISION]**; recommended **20**. The drawn IDs are listed in
  the commit that makes this document binding.
- **Contamination**: the adapter is developed only on ARE's tutorial scenarios
  and the execution, search and ambiguity splits. No adaptability or time
  scenario's task is read before the pilot's runs, except the five smoke-test
  scenarios, which are excluded from the results.

## Models and judge

- **Models**, **[DECISION]**; recommended both:
  - **MiniMax M3.1 Flash** through ASI:Cloud. The paper's MiniMax model, M3,
    was withdrawn by ASI:Cloud on 2026-12-08, so this is its replacement, a
    different model. The paper's M3 results stand as recorded.
  - **Gemini 3.8 Flash**, the paper's other model, unchanged.
- **Judge**: ARE judges some checks with a model. One judge is used for every
  run, both systems and both models, so it treats them alike,
  **[DECISION]**; recommended **Gemini 3.8 Flash**.

## Settings

- ARE 1.2.0 in `integrations/gaia2/.venv`, Python 3.13, installed against
  `integrations/gaia2/constraints.txt`.
- Runner: `are-benchmark run -d <local files>` per split, `--executor_type
  thread`, under `integrations/gaia2/tools/count_tokens.py`.
- `--simulated_generation_time_mode fixed`, so model latency doesn't move
  simulated time, and results don't depend on how fast a provider was.
- ARE's default notification level (MEDIUM), turns, step limits and the
  31-minute scenario timeout.
- **3 runs** per scenario, system and model.
- Order: for each scenario, A and B are run back to back, alternating which
  goes first, so a provider's slow or failing hour hits both.

## Measures

- **Primary**: ARE's verdict per run (success or failure), as its validator and
  judge decide.
- **Secondary**:
  - tokens, model calls and failed calls per run (from `count_tokens.py`),
    and wall time;
  - runs that hit the step limit or the timeout;
  - for B, impetus's decisions per run (continue, wait, resume or act).
- **Infrastructure failures** (the model provider erroring, as when M3 was
  withdrawn) are not counted as either system's failure: the run is redone
  once; if it fails again it is reported and left out of both systems for that
  scenario.

## Analysis

Per split and model:

- Success rate for A and for B, over the N scenarios × 3 runs.
- The paired difference B − A, scenario by scenario (each scenario's success
  rate over its 3 runs), with a 95% bootstrap interval over scenarios (10,000
  resamples, seed 0).
- Tokens per run for A and B, and their ratio.

## The bar

This is a pilot: N scenarios per split are too few to confirm a small effect,
and the bar says so.

- **Promising** on a split, for a model: B's success rate is at least
  **10 percentage points** above A's, and the 95% interval of the difference
  lies above zero.
- **No harm**: on neither split, for neither model, is B more than **5
  points** below A, and B uses at most **1.5×** A's tokens.
- **Not promising**: anything else, reported as it is.

## Predictions

These are the authors' honest expectations, written down so they can fail.

1. **H1 is small or absent.** In adaptability ARE already notifies the agent of
   nearly every change, and Gemini waited correctly in the spike. A gain of 0
   to 10 points, more for MiniMax (which didn't wait in the spike) than for
   Gemini.
2. **H2 is larger.** In time, the agent has nothing to prompt it in 52 of 160
   scenarios, which is what timers are for. A gain of 5 to 20 points, if impetus
   reads the times from the task correctly.
3. **Both systems fail often**: below 50% success for both, since both models
   failed the execution scenario measured in the spike on one detail.
4. **B costs more**: 10% to 40% more tokens, for impetus's own interpretation
   calls and status notes, partly offset by fewer wasted steps while waiting.

## What counts

- **Promising on a split**: a larger, fully pre-registered follow-up on that
  split, with N sized from this pilot's effect, before any claim is made.
- **Not promising, no harm**: reported; the follow-up asks whether a different
  interface (for example, a stronger status note, or impetus choosing the
  agent's next tool) changes that, as a new hypothesis.
- **Harm**: reported, with what impetus did in the failing runs.

## Budget

Each scenario run costs about 1 to 2 million tokens
([measured](gaia2-spike.md#tokens-for-one-gaia2-scenario)), almost all prompt.
Runs = N × 2 splits × 2 systems × 3 runs, per model.

| N per split | Runs per model | Tokens per model (at ~1.5 M a run) | At MiniMax's list price ($0.15/M in) |
|---|---|---|---|
| 10 | 120 | ~180 M | ~$27 |
| **20** | **240** | **~360 M** | **~$54** |
| 30 | 360 | ~540 M | ~$81 |

Plus the smoke test (5 scenarios × 2 splits × 2 systems × 1 run per model) and
the judge's calls. ASI:Cloud's own price and any prompt caching are not yet
known; caching could cut input cost by about 90%.

- **Budget**, **[DECISION]**: the total the pilot may spend. If it runs out,
  the pilot stops at the end of the current scenario and reports what was run;
  scenarios are run in their drawn order, so a stopped pilot is a smaller
  random sample, not a biased one.

## Steps

1. Fill the three decisions, draw and list the scenario IDs, and commit: this
   document is binding from that commit.
2. Write the adapter in `integrations/gaia2/`, with its tests, including the
   test that impetus sees only what the agent sees.
3. **Smoke test**: the 5 smoke scenarios per split, 1 run per system and model.
   It is for finding crashes and wiring faults, not for tuning: any change after
   it is committed separately and says why, and its results are reported but not
   counted.
4. **Pilot**: the N scenarios per split, 3 runs each, as above.
5. Report against the hypotheses, the bar and the predictions, including every
   miss, with the traces and token totals committed.

## Reproducibility

Runs with a model are not deterministic and cannot be replayed from recordings
as impetus's own evaluation can. What is committed instead: the scenario IDs
and dataset revision, every setting above, the adapter's code, and for each
run its ARE trace, verdict and token totals.
