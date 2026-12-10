# Gaia2 pilot: does impetus help an agent wait and act on time?

A pre-registered test (Part 3: external validity). Committed **before** the
adapter is written and before anything is measured; any later change is made in
a separate commit that says why. Built on
[`gaia2-compatibility.md`](gaia2-compatibility.md) and
[`gaia2-spike.md`](gaia2-spike.md).

> **Status: binding protocol, not yet run.** Drafted in `8af4a97`; this commit
> fixes its open decisions (20 scenarios per split, both models, Gemini 3.8
> Flash as judge) and lists the drawn scenarios. The adapter is written after
> it. The authors will not run the pilot themselves: it is published so that
> anyone with the budget can run it exactly as declared and report the result.
> See [Running the pilot](#running-the-pilot). Deviations since: see
> [Deviations](#deviations).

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
  **N = 20** for the pilot, disjoint from the smoke set, drawn with
  `integrations/gaia2/tools/select_scenarios.py` (a fresh
  `random.Random(20261208)` per split, sampling 25 from the sorted IDs: the
  first 5 are the smoke test, the rest the pilot). The draw is listed in
  [The scenarios](#the-scenarios).
- **Contamination**: the adapter is developed only on ARE's tutorial scenarios
  and the execution, search and ambiguity splits. No adaptability or time
  scenario's task is read before the pilot's runs, except the five smoke-test
  scenarios, which are excluded from the results.

## Models and judge

- **Models**: both.
  - **MiniMax M3.1 Flash** through ASI:Cloud. The paper's MiniMax model, M3,
    was withdrawn by ASI:Cloud on 2026-12-08, so this is its replacement, a
    different model. The paper's M3 results stand as recorded.
  - **Gemini 3.8 Flash**, the paper's other model, unchanged.
- **Judge**: ARE judges some checks with a model. One judge is used for every
  run, both systems and both models, so it treats them alike: **Gemini 3.8
  Flash**.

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

- **What the full plan needs**: about **800 million tokens** in all (720
  million for the pilot, about 60 million for the smoke test, plus the judge),
  about $120 for MiniMax's share at its list price; Gemini 3.8 Flash's price was
  not found. A runner should budget about $150 or more.
- **A runner with less** may run fewer scenarios, but only by stopping early,
  never by choosing: scenarios are run in their drawn order, and a run that
  stops reports every scenario completed so far, for both systems. A stopped
  pilot is then a smaller random sample of the same draw, not a biased one. A
  runner may also run one model only, saying so. Nothing else may change:
  any other departure (different scenarios, models, settings, judge or runs)
  is a different experiment and must be reported as one.

## Steps

1. ~~Fill the decisions, draw and list the scenario IDs, and commit.~~ Done:
   this document is binding from that commit.
2. Write the adapter in `integrations/gaia2/`, with its tests, including the
   test that impetus sees only what the agent sees.
3. **Smoke test**: the 5 smoke scenarios per split, 1 run per system and model.
   It is for finding crashes and wiring faults, not for tuning: any change after
   it is committed separately and says why, and its results are reported but not
   counted.
4. **Pilot**: the N scenarios per split, 3 runs each, as above.
5. Report against the hypotheses, the bar and the predictions, including every
   miss, with the traces and token totals committed.

## Running the pilot

The authors will not run this pilot. Anyone may, at their own cost, by
following this document. To keep a run comparable:

- Use the code at the commit the runner names, the scenarios listed below, the
  settings above, and `integrations/gaia2/`'s run script once the adapter
  exists; its instructions will be in `integrations/gaia2/README.md`.
- Record which models and judge actually answered (a provider may withdraw a
  model, as ASI:Cloud did with MiniMax M3), every infrastructure failure, and
  the token totals per run.
- Report all of it, against [The bar](#the-bar) and the
  [Predictions](#predictions), including scenarios where impetus did worse.
- Departures from this protocol are allowed only as described in
  [Budget](#budget); anything else is a different experiment.

## The scenarios

Drawn by `select_scenarios.py` as declared above, at dataset revision
`78ea3bdbdeec2bdcd6afa5420915d8a22f23ed99`, in drawn order (the order they are run).

**Adaptability**

- Smoke test: `scenario_universe_28_cjvr3k`, `scenario_universe_22_dwshqq`, `scenario_universe_21_5flf8t`, `scenario_universe_29_096dyu`, `scenario_universe_25_9lmzbc`
- Pilot: `scenario_universe_24_cbhckm`, `scenario_universe_22_4bgywn`, `scenario_universe_26_h06p03`, `scenario_universe_23_7qvlu8`, `scenario_universe_28_ugxuzm`, `scenario_universe_28_za7aed`, `scenario_universe_23_izo0ml`, `scenario_universe_29_fqdxfe`, `scenario_universe_26_9724nb`, `scenario_universe_25_jq4vg3`, `scenario_universe_25_a3fics`, `scenario_universe_21_kgqyjr`, `scenario_universe_21_ejxzy0`, `scenario_universe_30_4bsj3n`, `scenario_universe_22_txmcil`, `scenario_universe_27_g908d8`, `scenario_universe_22_6gvby5`, `scenario_universe_24_iv4qe0`, `scenario_universe_21_u71y3v`, `scenario_universe_29_8c9am2`

**Time**

- Smoke test: `scenario_universe_28_nt4j7v`, `scenario_universe_22_z079yy`, `scenario_universe_21_gjw61a`, `scenario_universe_29_dp3q6c`, `scenario_universe_26_mqj9au`
- Pilot: `scenario_universe_26_35z00o`, `scenario_universe_22_ejtmve`, `scenario_universe_27_fcbx0i`, `scenario_universe_24_3d4pbi`, `scenario_universe_28_vgf42p`, `scenario_universe_29_71j6lf`, `scenario_universe_24_ui56cj`, `scenario_universe_30_1wy3gh`, `scenario_universe_27_daamy9`, `scenario_universe_26_wnyxut`, `scenario_universe_26_niwe5p`, `scenario_universe_21_xvc7uo`, `scenario_universe_21_ti5ym5`, `scenario_universe_30_7mb4ye`, `scenario_universe_23_94q296`, `scenario_universe_27_x7bjyw`, `scenario_universe_22_ngxytm`, `scenario_universe_26_6ko4br`, `scenario_universe_22_5ao19r`, `scenario_universe_29_wupkjw`

## Reproducibility

Runs with a model are not deterministic and cannot be replayed from recordings
as impetus's own evaluation can. What is committed instead: the scenario IDs
and dataset revision, every setting above, the adapter's code, and for each
run its ARE trace, verdict and token totals.

## Deviations

Each made in its own commit, saying why.

1. **`scenario_universe_27_daamy9` (time, pilot) is reported apart from the
   analysis** (2026-12-10). While drafting the timing scenarios
   ([`gaia2-timing.md`](gaia2-timing.md)), the authors printed the events,
   including the task, of the first scenario in the time split's file, to learn
   Gaia2's event format. That scenario is in the time pilot's draw, so the
   [contamination](#scenarios) rule was broken for it. The adapter was already
   written and merged (PR #75) and was not changed afterwards, so nothing was
   tuned to it; but the rule is what makes the pilot clean, so this scenario
   is still run, in its drawn place, and its results are reported in their own
   section of the report, not in the analysis. The time pilot's analysis is over
   the other 19. `impetus_are.pilot` does this (`EXCLUDED`). The scenarios also
   printed then were `scenario_universe_22_9pq84p` (time) and
   `scenario_universe_21_5e0gvz` (adaptability), neither drawn, and
   `scenario_universe_22_dwshqq` (adaptability), a smoke-test scenario, which is
   not counted anyway.
2. **ARE's judge reads its verdicts in any case** (2026-12-10). Found in the
   timing pilot's smoke test ([`gaia2-timing-pilot.md`](gaia2-timing-pilot.md#deviations)):
   ARE's checkers look for exactly `[[True]]` or `[[Success]]`, Gemini 3.8 Flash
   (this pilot's judge too) writes `[[true]]`, and an unread answer counts as a
   rejection, so no email could pass. `impetus_are.run` now reads the verdict
   ignoring case, for both systems alike; the judge, its prompts and model are
   unchanged.
3. **impetus reads a yes through markdown** (2026-12-10). Also found in the
   timing smoke test: the controller missed MiniMax M3.1 Flash's `**Yes.**` when
   asking whether a notification is the awaited event, and held the agent for
   an hour. It now reads the first word ignoring markdown and punctuation. The
   adapter postdates this protocol, but the change is recorded since it changes
   system B.
4. **impetus asks whether a notification could be the awaited event**
   (2026-12-10). Also from the timing smoke test
   ([deviation 3 there](gaia2-timing-pilot.md#deviations)): asked whether
   `New email received from <the awaited sender>` *shows* the awaited email had
   arrived, Gemini said no, and impetus held the agent for an hour. The
   controller now asks whether it *could be* the awaited event, and tells the
   agent to check. This changes system B for this pilot too.
