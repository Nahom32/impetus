# Timing pilot: does impetus make ARE's agent act at the right time?

A pre-registered test on the eight timing scenarios
([`gaia2-timing.md`](gaia2-timing.md)). It is committed **before** any run with
a model; any later change is made in a separate commit that says why.

> **Status: run on 2026-12-10**; results in
> [`gaia2-timing-pilot-results.md`](gaia2-timing-pilot-results.md) (not
> promising for Gemini, harm for MiniMax). Originally: **binding protocol, not yet run.** About $7 of model calls in all
> ([Budget](#budget)), against about $150 for the Gaia2 pilot
> ([`gaia2-pilot.md`](gaia2-pilot.md)). Who runs it is not decided here:
> anyone may, as declared, with `impetus_are.pilot` ([Running it](#running-it)).

## What this can and cannot show

The scenarios and impetus's controller were both written by impetus's authors,
and the scenarios test exactly what the controller is for: waiting for an
event or a time, then acting. So this pilot asks whether impetus **can do what
it is designed to do** inside ARE, with a real model, judged by ARE's own judge.
It cannot show that impetus helps on tasks it was not designed around; that is
the Gaia2 pilot's question, on scenarios nobody chose for impetus. A positive
result here is a reason to fund that one; a null result here would mean the
Gaia2 pilot is unlikely to show anything.

Eight scenarios are also few. The analysis is a per-scenario table first, and
the bar is set so that only a large, consistent difference counts.

## Hypothesis

- **H (timing)**: with impetus, ARE's agent succeeds on more of the eight
  scenarios' runs than without it, with the same model.
- **No harm**: with impetus, it does not succeed on fewer runs by more than the
  margin in [The bar](#the-bar), and costs at most 1.5 times as many tokens.

## Systems

As in the Gaia2 pilot ([Systems](gaia2-pilot.md#systems)), and with its code:
both run ARE 1.2.0's default agent with the same model and settings.

- **A, ARE alone.**
- **B, ARE with impetus**: the controller of PR #75 attached to the agent's
  model engine (`integrations/gaia2/impetus_are/`), deciding before every step
  to continue, wait, or act. It sees only what the agent sees.

**Frozen**: the adapter's `hook.py`, `controller.py`, `pack.py`, `host.py` and
`run.py` as at this commit. Changing any of them before the runs is a
[deviation](#deviations).

## Scenarios

The eight scenarios of `integrations/gaia2/tools/build_timing.py`, built from
Gaia2 at dataset revision `78ea3bdbdeec2bdcd6afa5420915d8a22f23ed99`, each file
identified by its SHA-256 (`impetus_are/timing.py`; the runner refuses a file
that differs). Run in this order:

1. `wait_for_email`
2. `act_at_a_time`
3. `give_up_on_a_reply`
4. `ignore_unrelated_mail`
5. `wait_for_two_replies`
6. `act_at_two_times`
7. `change_after_done`
8. `act_on_what_it_says`

**Smoke test**: `wait_for_email` and `act_at_a_time`. Unlike the Gaia2 pilot,
these two stay in the pilot as well, since the authors wrote every scenario and
there is no unseen set to protect. Smoke results are reported but not counted.
(Since [deviation 3](#deviations), these two are run in the pilot but left out
of the analysis against the bar.)

## Models, judge and settings

- **Models**: both. **MiniMax M3.1 Flash** through ASI:Cloud, and **Gemini 3.8
  Flash**.
- **Judge**: **Gemini 3.8 Flash** for every run.
- **Settings**: as in the Gaia2 pilot ([Settings](gaia2-pilot.md#settings)):
  ARE 1.2.0 installed against `constraints.txt`, `--simulated_generation_time_mode
  fixed`, ARE's defaults otherwise, A and B back to back per scenario,
  alternating which goes first.
- **Runs**: **5** per scenario, system and model (more than the Gaia2 pilot's
  3, because runs are cheap and scenarios few): 160 runs.

## Measures

- **Primary**: ARE's verdict per run.
- **Secondary**:
  - **ended early**: the agent told the user it was done before the turn's
    last expected action was due (less the judge's 10 s of slack), read from
    ARE's trace. This is the failure the scenarios are built to provoke;
  - tokens, model calls and failed calls per run, and wall time;
  - for B, impetus's decisions per run.
- **Infrastructure failures**: as in the Gaia2 pilot (a run whose model calls
  all failed is redone once; if it fails again it is left out of both systems).

## Analysis

Per model:

- A table: each scenario's success rate for A and B over its 5 runs, and how
  many runs ended early.
- Success rate for A and B over all 8 × 5 runs, and the difference B − A (the
  mean of the 8 per-scenario differences).
- An **exact sign-flip test** of that mean (two-sided, all 2⁸ sign assignments
  of the 8 differences): with 8 scenarios a bootstrap interval is unreliable.
- Tokens for A and B, and their ratio.

`impetus_are.pilot report --phase timing` writes all of it.

## The bar

- **Promising**, for a model: B − A is at least **20 points**, the sign-flip p
  is at most **0.05**, and B uses at most **1.5×** A's tokens. (With 8
  scenarios, p ≤ 0.05 needs nearly every scenario to favour B.)
- **Harm**, for a model: B is more than **10 points** below A, or uses more than
  1.5× A's tokens.
- **Not promising**: anything else, reported as it is.

## Predictions

Written from reading the controller, so they can fail.

1. **B helps where the task names one event or one time.** On
   `wait_for_email`, `act_at_a_time`, `ignore_unrelated_mail`,
   `wait_for_two_replies` and `act_on_what_it_says`, impetus reads the event or
   time from the task and holds the agent until it comes, so B ends early less
   often than A and succeeds more, by more for MiniMax (which didn't wait in the
   spike) than for Gemini (which did).
2. **B does not help on `act_at_two_times`.** The controller's plan has one
   "not before" time, so it holds the agent until the first time (120 s) and
   then lets it go; the agent may then send both emails at once and fail.
3. **B may fail `give_up_on_a_reply`.** If impetus reads the task as waiting for
   Luís's reply, it waits up to its one-hour limit, not three minutes, and acts
   too late; it succeeds only if it reads the deadline as a "not before" time.
4. **No difference on `change_after_done`**: impetus holds nothing after the
   agent reports, and the change starts a new turn either way.
5. **Overall**: B above A by 10 to 30 points for MiniMax, 0 to 15 for Gemini;
   promising for MiniMax at best, not for Gemini.
6. **Tokens**: B within 1.2× A: one extra call to read the task, a few to match
   notifications, against fewer steps spent while waiting.

## What counts

- **Promising for a model**: report it as evidence that impetus can do its job
  inside ARE, with the caveat in
  [What this can and cannot show](#what-this-can-and-cannot-show); it is the
  case for funding the Gaia2 pilot, not a result on Gaia2.
- **Not promising**: report it, with the per-scenario table and what impetus
  decided in the failing runs; fixing a controller weakness (such as
  predictions 2 and 3) is a new version, tested in a new pre-registered run.
- **Harm**: report it, with what impetus did in the failing runs.

## Budget

Estimated at about 200 k tokens per run (the prompt is about a quarter of
Gaia2's; [`gaia2-timing.md`](gaia2-timing.md#cost)). 160 runs plus 8 smoke
runs is about 34 M tokens, plus the judge: **about 40 M tokens, about $7**.

- **Token cap: 80 M** (twice the estimate), all models, systems and the judge;
  the runner stops when it is reached.
- If the smoke test shows runs costing more than 2.5 times the estimate, the
  runner may stop or run one model only, saying so; nothing else may change.
  A run that stops early reports every scenario completed, in the declared
  order.

## Steps

1. ~~Build the scenarios, the runner and this protocol, and commit.~~ This
   commit.
2. **Smoke test**: the two smoke scenarios, 1 run per system and model.
   For crashes, wiring faults and the cost estimate, not tuning: any change after
   it is committed separately and says why.
3. **Pilot**: the eight scenarios, 5 runs each, as above.
4. Report against the hypothesis, the bar and the predictions, including every
   miss, with the ledger, report and ARE's traces committed.

## Running it

From the repository root, with the environment and keys of the Gaia2 pilot
([`integrations/gaia2/README.md`](../integrations/gaia2/README.md), steps 1 and
3):

```sh
export PYTHONPATH=integrations/gaia2
P=integrations/gaia2/.venv/bin/python
$P integrations/gaia2/tools/build_timing.py --out local-gaia2
$P -m impetus_are.pilot run --phase timing-smoke --local local-gaia2 --out pilot-out \
    --token-cap 80000000
$P -m impetus_are.pilot run --phase timing --local local-gaia2 --out pilot-out \
    --token-cap 80000000
$P -m impetus_are.pilot report --phase timing --out pilot-out
```

The smoke test and the pilot each count their own tokens against the cap.

## Deviations

Each made in its own commit, saying why.

1. **ARE's judge reads its verdicts in any case** (2026-12-10, after the first
   smoke test). ARE's checkers look for exactly `[[True]]` or `[[Success]]`,
   and count an answer with neither as a rejection. Gemini 3.8 Flash, the
   declared judge, writes `[[true]]`, so in the smoke test every email (`send_email`,
   `reply_to_email`) failed the signature and tone checks whatever the agent
   wrote, in both systems: calling the checkers directly on a correct reply
   gave `[[true]]` from both. `impetus_are.run` now reads the verdict ignoring
   case (`read_verdicts_in_any_case`), for A and B alike. It changes how the
   judge's answer is read, not the judge, its prompts or its model. `run.py`
   was frozen; this is the change.
2. **impetus reads a yes through markdown** (2026-12-10, after the first smoke
   test). impetus asks the model whether a notification is the awaited event,
   and read only a reply starting with "yes". MiniMax M3.1 Flash answers
   `**Yes.**` (checked with one direct call), so in the smoke test impetus did
   not recognise Kaia's email in `wait_for_email` and held the agent for its
   one-hour limit, failing the run. `controller.py` now reads the first word,
   ignoring markdown and punctuation (`says_yes`). `controller.py` was frozen;
   this is the change. It affects B only, and fixes a fault in reading the
   model's answer, not impetus's decisions.
3. **impetus asks whether a notification *could be* the awaited event, and
   the two smoke scenarios are left out of the bar** (2026-12-10, after the
   second smoke test). With deviations 1 and 2 in place, 7 of 8 smoke runs
   passed. The eighth, Gemini with impetus on `wait_for_email`, failed because
   impetus again held the agent for an hour: Gemini read the task as waiting for
   "an email from Kaia Nakamura with the restaurant", ARE's notification says
   only `New email received from kaianakamura@gaia2mail.com`, and asked whether
   that *shows* the awaited event had happened, Gemini answered `No`
   (reproduced with direct calls). This is a weakness of the controller's
   design, not a parsing fault, so fixing it is a change made after seeing a
   scenario's result. The fix: the controller now asks whether the notification
   *could be* the awaited event (answer yes when, for example, it comes from the
   expected person, even without every detail), and its note tells the agent the
   event *may* have arrived and to check it. It was checked only on the smoke
   scenario's notification and on an invented unrelated one (both models: yes
   and no, as intended), not on any counted scenario. Because it was designed
   after seeing `wait_for_email` fail, **`wait_for_email` and `act_at_a_time` are
   run and reported but left out of the analysis against the bar**, which is
   over the other **6** scenarios (the sign-flip test's smallest p with 6 is
   2/64 ≈ 0.031, so the bar can still be met, by B being ahead on all 6).
   `controller.py` was frozen; this is the change. The authors chose this
   (option 1) over running as frozen and reporting the weakness, because the
   pilot exists to test what impetus is for, and a known reading fault would
   have dominated its result.
4. **Each run's actions are committed instead of ARE's full traces**
   (2026-12-10, after the pilot). Step 4 said to commit ARE's traces. Each trace
   carries the whole Gaia2 universe the scenarios are built on (103 MB for the
   160 runs), and this repository commits no dataset content. Committed instead,
   in [`gaia2-timing-pilot-results/`](gaia2-timing-pilot-results/): the ledger,
   the report, and for every run the agent's actions with their times and
   arguments, and the judge's verdict and rationale (`actions.jsonl`). The full
   traces can be regenerated only by rerunning; they were kept locally.
