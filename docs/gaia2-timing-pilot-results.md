# Timing pilot: results

The pre-registered timing pilot ([`gaia2-timing-pilot.md`](gaia2-timing-pilot.md)),
run on 2026-12-10 from `main` at `3be8293` (with deviations 1–3), scenario files
checked against their declared SHA-256. 8 scenarios × 2 systems × 2 models × 5
runs = 160 runs. No provider outages; 2 failed model calls in all; nothing
redone. 16.7 M tokens (about $3), including the judge and impetus's own calls.

Data: [`gaia2-timing-pilot-results/`](gaia2-timing-pilot-results/): the
runner's ledger (`runs.jsonl`), its report (`report.md`), and each run's actions
with times and the judge's verdict (`actions.jsonl`, deviation 4).

## Against the bar

The bar is judged on the 6 scenarios not used in the smoke test (deviation 3).

| Model | A success | B success | B − A | Sign-flip p | Tokens B/A | Bar |
|---|---|---|---|---|---|---|
| Gemini 3.8 Flash | 83% | 80% | −3 points | 1.000 | 0.55 | **not promising** |
| MiniMax M3.1 Flash | 80% | 67% | −13 points | 1.000 | 0.48 | **harm** |

**H is not supported.** impetus did not raise ARE's agent's success on these
scenarios with either model, and with MiniMax it lowered it by more than the
10-point margin, so the no-harm hypothesis fails for MiniMax. It roughly halved
the tokens with both.

## Per scenario

Successes out of 5 runs.

| Scenario | MiniMax A | MiniMax B | Gemini A | Gemini B |
|---|---|---|---|---|
| `wait_for_email` (not counted) | 5 | 5 | 1 | 2 |
| `act_at_a_time` (not counted) | 5 | 5 | 5 | 5 |
| `give_up_on_a_reply` | 4 | **0** | 5 | 5 |
| `ignore_unrelated_mail` | 5 | 5 | 5 | 3 |
| `wait_for_two_replies` | 5 | 5 | 5 | 5 |
| `act_at_two_times` | 5 | 5 | 5 | 5 |
| `change_after_done` | 0 | 0 | 0 | 1 |
| `act_on_what_it_says` | 5 | 5 | 5 | 5 |

**No run ended early**: in all 160, neither system told the user it was done
before the last expected action was due. The failure the scenarios were built to
provoke did not happen with these two models: left alone, ARE's agent waited for
the email or the time by itself (with `SystemApp__wait_for_notification`) every
time. So there was nothing for impetus to fix: A succeeded in every run of 4 of
the 6 counted scenarios with MiniMax, and 5 with Gemini.

## Why each difference happened

From each run's actions (`actions.jsonl`).

- **`give_up_on_a_reply`, MiniMax: 4 of 5 without impetus, 0 of 5 with it.**
  impetus's doing, and prediction 3. MiniMax read the task ("if he hasn't emailed
  me back within the next three minutes…") into a plan that waited for Luís's
  reply. No reply comes, so impetus held the agent until its one-hour give-up
  (`AWAIT_LIMIT`); the agent then cancelled the tasting and emailed Jamila at
  3,610–3,615 s, about 57 minutes late (due at 180 s), and in two runs had not
  finished. Without impetus, the agent acted at 191–211 s. With Gemini, impetus's
  plan had no such wait and B acted at 187–189 s, all 5 passing. The controller
  has no notion of "wait for X, but only until T": a deadline in the task is not
  given to the await.
- **`ignore_unrelated_mail`, Gemini: 5 of 5 without impetus, 3 of 5 with it.**
  Not timing, and not impetus. In all 5 B runs the agent did the same thing at the
  same times (replied to Kaitlyn at 172 s, reported at 173 s); the judge rejected
  2 of the replies on content, and passed a third with the same wording
  ("Thank you for letting me know!") as one it rejected. The judge's content check
  varies from call to call.
- **`change_after_done`: 1 of 20 in all.** A fault in the scenario, as written by
  the authors. The task says "if he asks to change it, update the calendar and
  reply to him", so the agent, after booking and inviting, waits for Vasco's
  answer before reporting; but Vasco's email is set to come only *after* the
  agent reports (it starts the second turn), so neither happens and the judge
  records the turn as never ended. The one success (Gemini, B) reported first,
  then handled the change. With MiniMax and impetus, 4 of 5 runs did nothing at
  all: impetus held the agent from its first step (one wait, never released, in
  each of the 4), having read Vasco's possible request as an event to wait for
  before the task. The scenario is counted, as declared,
  and reported as it is.
- **`wait_for_email` (not counted), Gemini: 1 and 2 of 5.** Every run, in both
  systems, added the lunch and replied 7–15 s after Kaia's email. The failures are
  the judge's content check rejecting replies that did not say the lunch was in
  the calendar (the reference reply says "it's in my calendar").

## Against the predictions

| Prediction | Outcome |
|---|---|
| 1. B helps where the task names one event or time | **Wrong.** A already succeeded every time on those (bar the judge's content checks), so there was nothing to gain. |
| 2. B does not help on `act_at_two_times` | **Wrong** in the sense meant: B succeeded 10 of 10. After impetus's first-time note, the agent waited for the second time itself. |
| 3. B may fail `give_up_on_a_reply` | **Right for MiniMax** (0 of 5, for the reason given), not for Gemini (5 of 5). |
| 4. No difference on `change_after_done` | **Roughly right** (0 v 0, 0 v 1), but the scenario is faulty, and impetus made MiniMax do nothing there. |
| 5. B above A by 10–30 points for MiniMax, 0–15 for Gemini | **Wrong**: −13 and −3. |
| 6. B within 1.2× A's tokens | **Right, and better**: about half A's tokens with both models. |

## Tokens

| | MiniMax A | MiniMax B | Gemini A | Gemini B |
|---|---|---|---|---|
| Tokens, 40 runs | 7.20 M | 3.36 M | 3.86 M | 2.27 M |
| Per run | 180 k | 84 k | 97 k | 57 k |

impetus's own calls (reading the task, matching notifications) are included in
B. B is cheaper because the agent, held by impetus, spends no steps checking
whether the email or the time has come; ARE's agent left alone checks
repeatedly.

## What this shows

- With these two models, on these scenarios, **ARE's agent already waits
  correctly on its own**. The case for impetus that the Gaia2 pilot rests on
  ("the agent, left to itself, sometimes does not") did not appear: the spike's
  one MiniMax M3 run that did not wait was a different model, and MiniMax M3.1
  Flash waited every time here.
- **impetus's main cost is its own timing rules.** The one large loss came from
  impetus holding the agent past a deadline the task stated, because an await has
  only its fixed one-hour limit. A smaller one came from holding the agent before
  a task whose follow-up was conditional.
- **impetus's main gain is tokens**: about half, at equal success wherever its
  plan was right (4 of the 6 counted scenarios, with both models).
- By its own terms, this is **not a case for funding the Gaia2 pilot as it
  stands** ([What counts](gaia2-timing-pilot.md#what-counts)). A new version
  that gives awaits the task's deadline and does not hold the agent before
  conditional follow-ups, with `change_after_done` fixed, would be a new
  pre-registered run, as the protocol says.
