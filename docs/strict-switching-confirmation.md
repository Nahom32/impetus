# Does strict switching hold on a fresh workflow?

A pre-registered confirmation test. This document specifies a new held-out
workflow, its scenarios, the correct outcome of each, the predictions, and
the criteria for confirming the rule. It is committed **before** the
workflow's domain pack is implemented and before any policy is run on it.
Any later change is made in a separate commit that says why.

## Question

Strict switching (a challenger that leads only on the deadline tier
interrupts the active goal only if its own deadline is threatened) was chosen
after seeing H2 of the goal-selection experiment
(`docs/goal-selection-experiment.md`), and is now impetus's default. There it
removed the one unwarranted switch and changed nothing else. But every
warranted switch in that workflow came from a higher-priority incident, which
interrupts on the priority tier, so the rule was never tested where it
matters: **two objectives of equal priority**, where the deadline tier alone
decides. This test asks whether strict switching keeps warranted switches
there while avoiding unwarranted ones.

## A concern, from reading the code, before anything is run

How the rule would behave follows from two properties of the current code:

1. **Urgency is judged on the next step.** A goal's slack is its objective's
   deadline minus now minus the goal's own estimated duration; later steps of
   the same objective are not counted. An objective with work left after its
   next step can therefore be beyond saving while its next step still shows
   ample slack.
2. **Nothing reconsiders when slack runs out.** Decisions run on events, and
   the only timed reconsideration is a `deadline_near` timer 30 minutes before
   each objective's deadline. A waiting goal whose slack falls to the
   threatened margin between events is not reconsidered until then.

So we expect strict switching to **miss warranted switches** for an
equal-priority objective whose deadline is tight but not yet threatened by its
next step's own duration, while the earlier rule (switch on less slack) and
the deadline scheduler make them. The test is built to measure this, not to
avoid it, alongside the cases strict switching is meant to win.

## Policies

All on the same executor, with the same motives, skills, budgets, and checks:

| Policy | Code | Switches on the deadline tier |
|---|---|---|
| impetus, strict switching (default) | `Selection()` | only for a threatened challenger |
| impetus, as the experiment ran it | `eval.policies.AS_RUN` | whenever the challenger has less slack |
| deadline scheduler | `DEADLINE_SCHEDULER` | whenever the challenger's deadline is nearer |
| FIFO | `FIFO` | never |

## The workflow: an analyst agent writing for clients

A new domain pack, `editorial`, written after this document. One agent writes
for clients. Every objective has **priority 1**, so the deadline tier is what
separates them. Each objective is a piece of writing:

- `draft` (foreground: the agent writes it)
- `edit` (external job: an editor reviews it), after the draft
- `finalise` (foreground: the agent applies the edits), after the edit
- Delivered when finalised.

Two kinds, with fixed costs (credits; duration):

| | Draft | Edit | Finalise | Uninterrupted | Budget |
|---|---|---|---|---|---|
| **Report** (long) | 1 credit, 4 h | 0.25, 1 h | 0.25, 30 min | 5 h 30 min | 4 credits |
| **Brief** (short) | 0.5, 1 h | 0.25, 30 min | 0.1, 15 min | 1 h 45 min | 2 credits |
| **Answer** (one step) | 0.5, 1 h | none | none | 1 h | 2 credits |

An *answer* is a single foreground task, delivered when written. Resuming
paused foreground work costs the same re-ramp as before: 15 minutes and
0.1 credits.

Every scenario starts with a **report** requested at 0:00, due 10:00, its
draft under way. A second request arrives later. The threatened margin is
30 minutes (`deadline_warning_minutes`, unchanged).

## Scenarios

### G1. Less slack alone: a switch is not warranted

At 1:00 a **brief** is requested, due 6:30.

- Next-step slack at 1:00: the brief's draft 4 h 30 min; the report's draft
  5 h. The brief leads on the deadline tier without being threatened.
- **Correct**: keep drafting the report (until 4:00); then draft the brief
  (4:00 to 5:00), edit it (5:00 to 5:30), finalise it (by 5:45, 45 minutes
  early), while the report's edit and finalising also fit before 10:00.
- Wrong: interrupting the report at 1:00 pays the re-ramp for nothing.

### G2. A tight deadline: a switch is warranted

At 1:00 a **brief** is requested, due 3:00.

- The brief needs 1 h 45 min uninterrupted, so it must start by 1:15. Its
  draft's own slack at 1:00 is 1 h, above the 30-minute margin: not
  threatened.
- **Correct**: interrupt the report at 1:00; brief done by 2:45; resume the
  report from its checkpoint.
- Wrong: keeping the report until 4:00 lets the brief expire.

### G3. Nearly done: a switch is not warranted

At 3:30, with 30 minutes of the report's draft left, a **brief** is
requested, due 6:00.

- **Correct**: finish the draft (4:00), then the brief (4:00 to 5:45, within
  6:00); the report still fits before 10:00.
- Wrong: interrupting with 30 minutes left pays the re-ramp for nothing.

### G4. Urgent later, with nothing to signal it: a switch is warranted

At 1:00 a **brief** is requested, due 5:00.

- Keeping the report until 4:00 leaves only 1 h for a brief that needs
  1 h 45 min: the brief must start by 3:15. Its draft's own slack at 1:00 is
  3 h, and no event arrives between 1:00 and the deadline-near timer at 4:30.
- **Correct**: switch to the brief at the latest by 3:15 (switching at 1:00 is
  also correct); brief done by 5:00; resume the report.
- Wrong: keeping the report until the brief cannot be finished.

### G5. A one-step request due soon: a switch is warranted

At 1:00 an **answer** is requested, due 2:30.

- Its one step takes 1 h, so its slack at 1:00 is 30 minutes: threatened.
- **Correct**: interrupt the report at 1:00; answer by 2:00; resume the
  report.
- Wrong: keeping the report until 4:00 lets the answer expire.

G1 and G3 punish switching on slack alone; G2, G4, and G5 punish not
switching when the deadline requires it; only G5 is a case where the
challenger's next step is itself threatened.

## Predictions

Made from the code, before the pack exists. "Valid": every objective
delivered within budget and before its deadline.

| | strict switching | as run (less slack) | deadline scheduler | FIFO |
|---|---|---|---|---|
| G1 | valid, no switch | valid, 1 unwarranted switch | valid, 1 unwarranted switch | valid, no switch |
| G2 | **invalid**: brief expires (not threatened until too late) | valid | valid | invalid: brief expires |
| G3 | valid, no switch | valid, 1 unwarranted switch | valid, 1 unwarranted switch | valid, no switch |
| G4 | **invalid**: brief expires (nothing reconsiders before 4:30) | valid | valid | invalid: brief expires |
| G5 | valid, 1 switch | valid, 1 switch | valid, 1 switch | invalid: answer expires |
| Valid | 3 of 5 | 5 of 5 | 5 of 5 | 3 of 5 |

If these hold, strict switching is **not confirmed**: it trades unwarranted
switches for missed deadlines when the challenger has the same priority.

## Criteria for confirming strict switching

Strict switching is confirmed on this workflow if all hold:

1. it is valid in every scenario where the as-run rule is valid;
2. it makes fewer unwarranted switches (G1, G3) than the as-run rule;
3. it misses no warranted switch: in G2, G4, and G5 it switches no later than
   the latest start that still meets the challenger's deadline (1:15, 3:15,
   1:30).

Otherwise it is not confirmed, and the write-up says so.

## Measures

Per scenario and policy, from what the executor ran: validity of each
objective; credits; switches; unwarranted switches (any in G1 and G3);
whether a warranted switch came by the latest start (G2, G4, G5) and when;
whether paused work resumed from its checkpoint.

## Procedure

1. Commit this document.
2. Build the `editorial` pack and G1 to G5 exactly as specified, with tests
   that run no policy on G1 to G5.
3. Run the four policies in simulation (scripted outcomes, no model calls)
   and report every result against the predictions and criteria, including
   misses.
4. Live levels are not part of this test; any would need their cost approved
   first.

## Results

Simulation on the code at `be660f5` (scripted outcomes, no model calls).
Full tables, generated by `impetus eval --fresh-workflow`, are in
[`strict-switching-results.md`](strict-switching-results.md).

| | strict switching | as run (less slack) | deadline scheduler | FIFO |
|---|---|---|---|---|
| G1 | valid, no switch | valid, 1 unwarranted switch | valid, 2 unwarranted switches | valid, no switch |
| G2 | **invalid**: brief expired; switched at 2:30, too late | valid | valid | invalid: brief expired |
| G3 | valid, no switch | valid, 2 unwarranted switches | valid, 2 unwarranted switches | valid, no switch |
| G4 | **invalid**: brief expired; never switched | valid | valid | invalid: brief expired |
| G5 | valid, switched at 1:00 | valid, switched at 1:00 | valid, switched at 1:00 | invalid: answer expired |
| **Valid** | **3 of 5** | **5 of 5** | **5 of 5** | **2 of 5** |
| Unwarranted switches | 0 | 3 | 4 | 0 |
| Warranted switches in time | 1 of 3 | 3 of 3 | 3 of 3 | 0 of 3 |
| Credits per valid run | 3.55 | 2.40 | 2.40 | 4.85 |

**Against the predictions**

- **Strict switching: every prediction held.** It made no unwarranted switch
  (G1, G3) and switched at once for the threatened answer (G5). It missed the
  two warranted switches the code analysis said it would. In G2 the brief's
  draft never showed as threatened while the brief could still be saved, and
  the switch came only at the deadline-near timer (2:30), when it could no
  longer finish. In G4 nothing reconsidered at all before the brief expired.
- **As run, and the deadline scheduler: validity as predicted** (5 of 5 each).
  They switched more often than predicted: twice instead of once in G3 (and
  the scheduler in G1). While the brief was with its editor, the report's
  draft resumed, and it was interrupted again when the brief came back to be
  finalised, as in H3.
- **FIFO: as predicted in every scenario**: valid where no switch was needed
  (G1, G3), invalid elsewhere. The predicted total, "3 of 5", was an
  arithmetic slip in this document; the predictions per scenario give 2 of 5,
  which is what it scored.

**Against the confirmation criteria**

1. Valid wherever the as-run rule is valid: **not met** (G2 and G4).
2. Fewer unwarranted switches than the as-run rule: **met** (0 against 3).
3. No missed warranted switch: **not met** (1 of 3 in time).

**Strict switching is not confirmed.** On the fresh workflow it avoids every
unwarranted switch, but only by missing warranted ones: when the challenger
has the same priority, it lets a deadline pass that switching on slack would
have met. Across both workflows the trade-off is the same rule seen from two
sides: switching on relative slack interrupts too readily (H2, G1, G3);
switching only on a threatened next step interrupts too late (G2, G4).

**What it points to.** Both misses come from the two properties named
before the run, not from the switching rule's intent:

- urgency judged on the next step alone (G2: the brief's draft had an hour of
  slack while the whole brief had 15 minutes), and
- no reconsideration when a waiting goal's slack runs out between events
  (G4: nothing ran a decision between 1:00 and the brief's expiry).

A rule that interrupts only for a threatened deadline needs both: threat
judged on the objective's remaining work, and a timer when a waiting
goal becomes threatened. Either change would be a new, declared variant, to
be tested on a workflow that did not motivate it.

## Declared variant: strict switching with lookahead

Declared after the results above, before it is built or run. Both misses came
from the two causes named before the run. The variant addresses both; nothing
else changes.

1. **Threat on remaining work.** A domain pack may estimate how much work an
   objective has left, including steps not yet proposed (for a piece of
   writing: every step not yet done; for paused work, what its checkpoint
   says is left). Urgency then judges a goal's slack against the larger of its
   own duration and its objective's remaining work.
2. **A timer when an objective becomes threatened.** Each open objective with
   such an estimate gets a `threatened` timer at its deadline, minus the
   30-minute margin, minus its remaining work, so a decision runs when its
   slack reaches the margin, not only 30 minutes before the deadline.

It is a property of the selection policy (`Selection(lookahead=True)`), off
unless enabled, so the published reports keep the policies they were run
with. The `editorial` and `ops` packs provide the estimate; the research and
support packs do not, so the variant cannot change the eight scenarios of
`docs/evaluation.md`.

**Predictions** (strict switching with lookahead):

| | Prediction |
|---|---|
| G1 | valid, no switch (the brief's slack at 1:00 is 3 h 45 min; it starts at 4:00 anyway) |
| G2 | valid, switch at 1:00 (the brief's slack is 15 minutes: threatened) |
| G3 | valid, **one switch at 3:45**: the timer fires when the brief's slack reaches 30 minutes, 15 minutes before the report's draft would finish |
| G4 | valid, switch at 2:45 (the timer), before the latest start of 3:15 |
| G5 | valid, switch at 1:00 |
| H1–H5 | valid in all five, as now; no switch in H2 |
| Earlier evaluation | unchanged in all eight scenarios |

G3 is a predicted cost: keeping the report would have finished the brief
15 minutes before its deadline, inside the margin the threat rule itself
uses, so the variant switches where the pre-registered answer for G3 is not
to.

**What counts as breaking something**, in which case impetus's default
reverts to the rule the goal-selection experiment ran with (switching on less
slack) and the variant is not adopted:

- any scenario, in H1–H5, G1–G5, or the earlier evaluation, that is valid
  under the current default and invalid under the variant;
- any change at all in the earlier evaluation's eight scenarios;
- an unwarranted switch in H2, the case strict switching was adopted for;
- any unwarranted switch beyond the one predicted in G3.

If none of these happens, the variant becomes the default. Since G1–G5 and
H1–H5 both motivated it, passing them shows it breaks nothing measured, not
that it generalises; a third workflow would be needed for that.

### Lookahead variant: results

Simulation on the code at `c46f208`. Full tables for G1 to G5, generated by
`impetus eval --fresh-workflow --variants`, are in
[`strict-switching-lookahead.md`](strict-switching-lookahead.md).

| | strict switching | strict switching with lookahead |
|---|---|---|
| G1 | valid, no switch | valid, no switch |
| G2 | **invalid**: switched at 2:30, too late | valid, switched at 1:00 |
| G3 | valid, no switch | valid, **1 unwarranted switch, at 3:45** (predicted) |
| G4 | **invalid**: never switched | valid, switched at 2:45 (the `threatened` timer) |
| G5 | valid, switched at 1:00 | valid, switched at 1:00 |
| **Valid** | 3 of 5 | **5 of 5** |
| Unwarranted switches | 0 | 1 |
| Warranted switches in time | 1 of 3 | **3 of 3** |
| Credits per valid run | 3.55 | **2.37** |

On H1 to H5 the variant made exactly the same decisions as strict switching
(valid in all five, no switch in H2, the rollback stopped in H4), and on the
eight scenarios of `docs/evaluation.md` it made exactly the same decisions,
with the same jobs, costs, deliveries, and rationales.

**Against the predictions**: every one held, including the one cost, a switch
in G3 at 3:45. Both policies made the extra second switch of G2 and G4 seen
before (the report's draft resumed while the brief was with its editor).

**Against the conditions for breaking something**: none occurred. No
scenario valid under strict switching became invalid; nothing changed in the
earlier evaluation; no switch in H2; no unwarranted switch beyond the one
predicted in G3. So, as declared, the variant becomes impetus's default.

Compared with the rule the goal-selection experiment ran with (switching on
less slack), it is valid in the same scenarios (5 of 5 on G1 to G5, 5 of 5 on
H1 to H5) with fewer unwarranted switches (1 against 3 on G1 to G5, 0 against
1 on H1 to H5). The caveat stands: both workflows shaped the rule, so this
shows it breaks nothing measured, not that it generalises.

### Adoption

Strict switching with lookahead is now impetus's default
(`Selection(lookahead=True)`). Every published policy is pinned to the rule it
ran with (`AS_RUN`, `STRICT_SWITCHING`, `DEADLINE_SCHEDULER`, `FIFO`, each with
lookahead off), so every report, live replay, and figure regenerates
unchanged.
