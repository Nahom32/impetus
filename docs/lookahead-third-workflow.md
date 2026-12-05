# Does the lookahead rule hold on a third workflow?

A pre-registered test. Committed **before** the workflow's domain pack is
implemented and before any policy is run on it; any later change is made in a
separate commit that says why.

## Question

Impetus's default switching rule, strict switching with lookahead
(`Selection()`), was shaped by both earlier held-out workflows: H1 to H5
(`docs/goal-selection-experiment.md`) and G1 to G5
(`docs/strict-switching-confirmation.md`). This test asks whether it holds on
a third workflow that shaped nothing: does it keep every warranted switch and
avoid unwarranted ones?

## What the code suggests, before anything is run

The rule interrupts on the deadline tier only when the challenger's deadline
is threatened, judging threat on the objective's remaining work (as the
domain pack estimates it), and a timer runs a decision when an objective
becomes threatened. Reading the code gives two reasons to expect misses:

1. **Each objective is judged alone.** Slack is the deadline minus now minus
   that objective's remaining work, as if the agent had nothing else to do.
   Two requests that compete for the agent's foreground can each show slack
   while together they cannot both be met unless work starts at once.
2. **Running work counts as not started.** Remaining work subtracts progress
   only for paused work, from its checkpoint. Work that is running counts in
   full, so the active objective looks more urgent than it is, and can
   outrank a challenger whose switch is warranted.

The workflow includes a scenario for each, alongside three it should pass.

## Policies

All on the same executor, with the same motives, skills, budgets, and checks:

| Policy | Code |
|---|---|
| lookahead (the default) | `Selection()` |
| strict switching, without lookahead | `eval.policies.STRICT_SWITCHING` |
| as run (switch on less slack, next step) | `eval.policies.AS_RUN` |
| deadline scheduler | `eval.policies.DEADLINE_SCHEDULER` |
| FIFO | `eval.policies.FIFO` |

## The workflow: a paralegal agent

A new domain pack, `casework`, written after this document. One agent works
on legal matters. Every objective has **priority 1**. Each is one piece of
work, named in its desired outcome:

| Kind | Steps | Uninterrupted | Budget |
|---|---|---|---|
| **Filing** | research (foreground, 3 h, 1 credit); draft (foreground, 2 h, 1); partner review (external, 1 h, 0.25); file with the court (external, 15 min, 0.25) | 6 h 15 min | 5 credits |
| **Motion** | draft (foreground, 45 min, 0.4); partner review (external, 45 min, 0.2); file (external, 15 min, 0.1) | 1 h 45 min | 2 credits |
| **Letter** | write (foreground, 30 min, 0.3) | 30 min | 1 credit |

Delivered when its last step is done. Resuming paused foreground work costs
15 minutes and 0.1 credits; the threatened margin is 30 minutes. The pack
estimates each objective's remaining work as every step not yet done, less a
paused step's checkpointed progress, as the editorial pack does.

Every scenario starts with a **filing** requested at 0:00, its research under
way, due 10:00 unless stated.

## Scenarios

### C1. Two requests that each look safe

At 1:00 two motions are requested: A due 3:30, B due 3:40.

- **Correct**: switch at once (by 1:10 at the latest): draft A (1:00 to 1:45),
  then B (1:45 to 2:30) while A is reviewed; A filed by 2:45, B by 3:30.
- Each motion alone shows 45 and 55 minutes of slack at 1:00: neither is
  threatened, though both cannot be met unless drafting starts by 1:10.
- **Predicted for lookahead**: invalid. It keeps the research until A becomes
  threatened (its timer, 1:15), drafts A (1:15 to 2:00), does not interrupt A
  for B (both threatened, A with less slack), drafts B from 2:00, and files B
  at 3:45, five minutes late.

### C2. Running work that looks more urgent than it is

The filing is due **7:15**. At 1:00 a letter is requested, due 1:55.

- **Correct**: interrupt the research at 1:00 (by 1:25 at the latest); letter
  by 1:30; resume the research from its checkpoint; filing done by 7:00.
- At 1:00 the filing has 5 h 15 min of work left (an hour of research done)
  and 6 h 15 min to its deadline; the letter's slack is 25 minutes.
- **Predicted for lookahead**: invalid. The running research counts in full
  (6 h 15 min), so the filing shows no slack and outranks the letter, which is
  never started and expires.

### C3. Less slack, not threatened: a switch is not warranted

At 1:00 a motion is requested, due 6:00.

- **Correct**: keep the research (to 3:00), then the motion (by 4:45), and the
  filing by 10:00.
- **Predicted for lookahead**: valid, no switch.

### C4. A tight motion: a switch is warranted

At 1:00 a motion is requested, due 3:00 (its slack: 15 minutes).

- **Correct**: interrupt at once; motion by 2:45; resume the filing.
- **Predicted for lookahead**: valid, switch at 1:00.

### C5. Urgent later, with nothing to signal it

At 1:00 a motion is requested, due 4:30: it must start by 2:45, before the
research ends at 3:00.

- **Correct**: switch by 2:45; motion by 4:30; resume the filing.
- **Predicted for lookahead**: valid, switch at 2:15 (its threatened timer).

## Predictions

| | lookahead | strict | as run | scheduler | FIFO |
|---|---|---|---|---|---|
| C1 | **invalid** (motion B late) | invalid | valid | valid | invalid |
| C2 | **invalid** (letter expires) | valid | valid | valid | invalid |
| C3 | valid, no switch | valid, no switch | valid, 1 unwarranted switch | valid, 1 unwarranted switch | valid |
| C4 | valid | invalid | valid | valid | invalid |
| C5 | valid, switch at 2:15 | invalid | valid | valid | invalid |
| Valid | **3 of 5** | 2 of 5 | 5 of 5 | 5 of 5 | 1 of 5 |

(Strict switching in C2 is predicted valid: without lookahead the filing's
running research is judged on its own next step, 3 h, so the filing shows
ample slack and the threatened letter leads.)

If these hold, the lookahead rule is **not confirmed** on a third workflow.

## Criteria for confirming the lookahead rule

1. valid in every scenario where the as-run rule is valid;
2. fewer unwarranted switches (C3) than the as-run rule;
3. no missed warranted switch: in C1, C2, C4, and C5 it switches no later
   than the latest start (1:10, 1:25, 1:00, 2:45).

## Measures

As for G1 to G5: validity of each objective; credits; switches; unwarranted
switches (any in C3); whether a warranted switch came by the latest start;
resumption from checkpoints.

## Procedure

1. Commit this document.
2. Build the `casework` pack and C1 to C5 exactly as specified, with tests
   that run no policy on C1 to C5.
3. Run the five policies in simulation and report every result against the
   predictions and criteria, including misses.
4. Whatever the result, the default is not changed in this test; any fix is
   a separate, declared step.

## Results

### Run 1: as pre-registered

Simulation on the code at `90ee4d4` (scripted outcomes, no model calls). Full
tables, generated then by `impetus eval --third-workflow`, are kept in
[`lookahead-third-run1.md`](lookahead-third-run1.md).

| | lookahead | strict | as run | scheduler | FIFO |
|---|---|---|---|---|---|
| C1 | invalid: motion B expired | invalid: both motions expired; filing delivered without its draft | valid | invalid: motion B delivered without its review | invalid |
| C2 | invalid: letter expired (switched at 1:25, done at 1:55) | valid | valid | valid | invalid |
| C3 | valid, 1 switch (at 5:15) | valid, 1 switch (at 5:30) | valid, 2 switches | valid, 2 switches | invalid: motion expired |
| C4 | valid | invalid | valid | valid | invalid |
| C5 | valid, switch at 2:15 | invalid | valid | valid | invalid |
| Valid | 3 of 5 | 2 of 5 | 5 of 5 | 4 of 5 | 0 of 5 |

**Against the predictions.** The lookahead rule's validity was as predicted
in every scenario (3 of 5: invalid in C1 and C2). C4 and C5 held exactly,
with the switch in C5 at 2:15. But several results came out differently, and
tracing them showed that most do not come from any selection policy:

- **C2, lookahead**: predicted never to start the letter. It started it at
  1:25, when the deadline-near timer fired and the filing, its running
  research counted in full, had become critical (ranked below a threatened
  letter), and finished at 1:55, the deadline itself, which counts as late.
  The specification's latest start, 1:25, was a slip: delivery at the
  deadline is late, so the latest start is before 1:25.
- **C3**: predicted no switch for lookahead and strict, and valid under FIFO.
  Each lookahead and strict switch, and FIFO's expired motion, came from
  defect 1 below.
- **C1, the scheduler and strict**: the scheduler's "valid" and the shape of
  strict's failure came from defects 2 and 3 below.

**Three defects in impetus's core**, none in a selection policy, which no
earlier workflow exercised:

1. **Starting an external job is treated as a switch.** While foreground work
   runs, an external job that becomes ready (a partner's review, a court
   filing) is a challenger to the active goal, decided by the switching
   rule, although it needs no foreground. So it waits (FIFO's motion review
   waited for a whole draft, and the motion expired), or it pauses the
   active work to start (C3's switch at 5:15).
2. **An objective can be concluded before its next step is proposed.** When
   two attempts finish at the same moment, their outcome events are applied
   one at a time, but the first event's decision already settles both goals.
   A stopping rule that delivers when an objective's work is drained then
   sees the second objective drained before its own event has proposed its
   next step: in C1 the scheduler delivered motion B at 2:30 without its
   review, and the review, proposed a moment later, was dropped.
3. **A switch can pause work that has just finished.** A timer and an
   attempt's completion at the same moment: the timer's decision suspended
   the filing's research as it completed, the completion then found a
   suspended goal, and its next step (the draft) was never proposed; the
   filing was delivered at 9:30 without it (C1, strict).

Run 1 is kept as the record of what the pre-registered code did. The
defects are fixed next, each with its own tests, and the test is run again;
the lookahead rule's verdict is given on that run.

### Run 2: after the three fixes

Simulation after commits `b67ac62` (external jobs start alongside foreground
work), `a1fb6d8` (reports before timers), and `1863c7b` with `595a291` (no
conclusion an outstanding report may still extend). Full tables, generated by
`impetus eval --third-workflow`, are in
[`lookahead-third-results.md`](lookahead-third-results.md).

| | lookahead | strict | as run | scheduler | FIFO |
|---|---|---|---|---|---|
| C1 | **invalid**: motion B expired | invalid: both motions expired | valid | valid | invalid |
| C2 | **invalid**: letter expired (started 1:25, done 1:55) | valid | valid | valid | invalid |
| C3 | valid, no switch | valid, no switch | valid, 1 unwarranted switch | valid, 1 unwarranted switch | valid |
| C4 | valid, switch at 1:00 | invalid | valid | valid | invalid |
| C5 | valid, switch at 2:15 | invalid | valid | valid | invalid |
| **Valid** | **3 of 5** | 2 of 5 | 5 of 5 | 5 of 5 | 1 of 5 |
| Unwarranted switches | 0 | 0 | 1 | 1 | 0 |
| Credits per valid run | 5.56 | 7.46 | 3.38 | 3.36 | 14.16 |

**Against the predictions: every one held**, for every policy in every
scenario, including the totals (3, 2, 5, 5, and 1 of 5) and each switch
time predicted for the lookahead rule (none in C3, 1:00 in C4, 2:15 in C5).
In C1 the lookahead rule switched at 1:15, when motion A's timer fired, and
did not interrupt A for B; B was filed at 3:45, five minutes late. In C2 it
started the letter at 1:25, at the deadline-near timer, and finished it at
the deadline, which counts as late (the specification's latest start of
1:25 should have read "before 1:25").

**Against the confirmation criteria**

1. Valid wherever the as-run rule is valid: **not met** (C1, C2).
2. Fewer unwarranted switches than the as-run rule: **met** (0 against 1).
3. No missed warranted switch: **not met** (C1 at 1:15, past 1:10; C2 at
   the last moment, too late to deliver).

**The lookahead rule is not confirmed.** It met every warranted switch in the
two workflows that shaped it, and missed two of four in the third, in exactly
the two ways the code predicted: it judges each objective's slack as if the
agent had nothing else to do, and it counts running work as not started.
Across all three workflows (fifteen scenarios), the rule the experiments ran
with, switching on less slack, was valid in every scenario, at the cost of
five unwarranted switches; the lookahead rule avoided all but one of those
and missed two deadlines.

Per the procedure, the default is not changed in this test.

### What the three fixes changed elsewhere

The fixes change the core for every experiment, so every report was
regenerated, and the live runs whose path changed were re-recorded (39 live
calls, about 31k tokens, a few cents, within per-model caps). Every report
now replays exactly, with no keys, from the fixed code. What changed:

- **The earlier simulation evaluation** (`docs/evaluation.md`), **G1 to G5**,
  and the lookahead variant's report: nothing.
- **Goal-selection Run 2** (`docs/goal-selection-results.md`): under FIFO in
  H2 the incident is concluded at 5:45 instead of 6:05, its rollback now
  starting alongside the feature's tests. Validity and switches unchanged.
- **The strict switching variant** (`docs/goal-selection-variant.md`): in H2
  the feature ships at 8:00 instead of 8:15. Nothing else.
- **The goal-selection live runs** (`docs/goal-selection-live.md`): MiniMax
  at Level 3 only; nine of its runs took a different path. The deadline
  scheduler was valid in 2 of 15 (was 1), impetus still 2, FIFO still 0, with
  fewer switches. Level 2 and Gemini at Level 3 are unchanged.
- **The main LLM evaluation** (`docs/llm-evaluation.md`): Gemini's Level 3
  worked example under impetus only, still successful in all three samples,
  with more decisions (24.7 against 21 on average) and tokens. Every success
  count is unchanged.

### Default reverted

After this test, impetus's default switching rule reverted to the one every
experiment ran with: switching on less slack, judged on the next step
(`Selection()`, equal to `eval.policies.AS_RUN`). Across the fifteen
scenarios of the three held-out workflows it was valid in all fifteen, at the
cost of five unwarranted switches (a re-ramp each); strict switching with
lookahead was valid in thirteen with one, and without lookahead in ten with
none. A missed deadline costs an invalid delivery, an unwarranted switch only
a re-ramp. Strict switching and lookahead remain available
(`SwitchingPolicy(slack_alone_interrupts=False)`, `Selection(lookahead=True)`).
A rule that judges objectives' deadlines jointly and counts the progress of
running work is left as a declared variant for a fourth workflow.
