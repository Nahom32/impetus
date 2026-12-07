# Interruption and resumption in the research and support domains

A pre-registered test. Committed **before** the packs are changed and before
any policy is run on these scenarios; any later change is made in a separate
commit that says why.

## Question

Milestone 1 asks that impetus interrupt useful work for a better reason (with
a recorded rationale), resume suspended work at the right event, and stop
within budget, **in both the research and support domains**. Stopping within
budget is shown in both. Interruption and resumption are shown only in the
ops, editorial, and casework packs, for two reasons:

1. **Every research and support scenario has one objective.** Nothing ever
   competes for the agent's attention.
2. **Neither pack has foreground work.** Every skill is an external job that
   runs alongside the others, so there is never anything to pause: the packs
   model an agent with unlimited attention.

This test asks whether impetus's default (`Selection()`) interrupts,
resumes, and stops correctly once these two domains model an agent with one
foreground and give it two objectives.

## Changes to the packs, all opt-in

Every existing scenario, report, and recorded live run uses the packs as they
are, so the changes are options whose defaults leave them unchanged:

| Pack | Option | Effect |
|---|---|---|
| support | `foreground = true` | The agent's own work holds its single foreground: searching known issues, replying to the customer, diagnosing from logs, reproducing in a sandbox. Asking for logs (the customer sends them) and filing a feature request (the product team does) stay external |
| research | `foreground = true` | Validating and rechecking results (the `validate` skill, which the evidence check also uses) and searching papers hold the foreground. Runs and reruns stay external jobs on the cluster |
| research | `comparisons = { <objective id> = [...] }` | The explainers a given objective compares; any other objective compares `explainers`, as now. Needed for two comparisons in one run |

**Break condition**: if any existing report (`docs/evaluation.md`, the
goal-selection, fresh, and third workflow reports, the LLM evaluation
replays) changes, the change to the pack is wrong and is reverted.

## Policies

All on the same executor, with the same motives, skills, budgets, and checks:

| Policy | Code |
|---|---|
| impetus (the default: switch on higher priority or less slack) | `Selection()` |
| strict switching | `eval.policies.STRICT_SWITCHING` |
| deadline scheduler | `eval.policies.DEADLINE_SCHEDULER` |
| FIFO | `eval.policies.FIFO` |

The lookahead rule is left out: it needs an estimate of each objective's
remaining work, which neither pack provides.

Resuming paused foreground work costs 15 minutes and 0.1 credits; the
threatened margin is 30 minutes. Delivery at the deadline itself is late.

## Research: two comparisons

Options: `foreground = true`; validating and rechecking cost 0.5 credits and
90 minutes (estimated and scripted alike). Every objective's budget is
10 GPU hours and 3 credits.

- **Comparison 1** (`obj_compare`): explainers A, B, C, requested at 0:00,
  priority 1, due 10:00. Runs (external, 3 GPU hours each): A and B take 1 h,
  C 6 h. Alone: runs from 0:00; A and B validated 1:00 to 2:30 (foreground);
  C rechecked 6:00 to 7:30; delivered 7:30.
- **Comparison 2** (`obj_second`): explainers D and E (30 min each),
  requested at **1:15**, while comparison 1's validation runs. Its runs start
  at once, alongside; both finish at 1:45, when its recheck (foreground,
  90 min) becomes ready, with 45 minutes of comparison 1's validation left.

### R1. A higher-priority comparison

Comparison 2 has **priority 2**, due 6:00.

- **Correct**: switch at 1:45 (the user ranked it higher); recheck it 1:45 to
  3:15; resume comparison 1's validation from its checkpoint at 3:15.
- **Predicted for impetus**: valid, one switch at 1:45 (priority tier).

### R2. A deadline that waiting would miss

Comparison 2 has priority 1, due **3:35**.

- Waiting for the validation (to 2:30) puts the recheck at 2:30 to 4:00,
  late. It must start by 2:00.
- **Correct**: switch by 2:00; comparison 2 by 3:35; resume comparison 1.
- **Predicted for impetus**: valid, one switch at 1:45. The recheck's slack
  is 20 minutes, so it is threatened.

### R3. Work that can wait

Comparison 2 has priority 1 and **no deadline**.

- **Correct**: keep the validation; recheck comparison 2 after it.
- **Predicted for impetus**: valid, no switch (comparison 1 ranks first on
  the deadline tier, so comparison 2 never outranks it).

### R4. Less slack, not threatened

Comparison 2 has priority 1, due **6:00**.

- Waiting puts its recheck at 2:30 to 4:00, well before 6:00: no switch is
  warranted.
- **Predicted for impetus**: valid, **one unwarranted switch** at 1:45. Its
  recheck has 2 h 45 min of slack against the validation's 6 h 45 min, and
  less slack alone interrupts under the default. This is the weakness the
  third workflow measured (5 unwarranted switches in 15 scenarios).

## Support: two tickets

Options: `foreground = true`; diagnosing costs 4 credits and **2 hours**
(estimated and scripted alike). The customer sends logs **1 hour** after
they are asked for. Searching finds known issue KB-17 with a workaround (10
min); replies take 15 min; the diagnosis finds the fix. Every ticket's
budget is 20 credits.

- **Ticket T-1** (`obj_ticket`): opened at 0:00, priority 1, due 8:00.
  Alone: logs asked for at 0:00 (external, arrive 1:00); search 0:00 to 0:10,
  workaround 0:10 to 0:25; diagnosis 1:00 to 3:00; fix sent 3:00 to 3:15.
- **Ticket T-2** (`obj_second`): opened at **1:30**, 30 minutes into T-1's
  diagnosis. Its logs are asked for at once and arrive at 2:30, when its
  diagnosis (2 h) becomes ready.

### S1. A higher-priority ticket

T-2 has **priority 2**, due 6:00.

- **Correct**: switch at 1:30; T-2's search and workaround; resume T-1's
  diagnosis while T-2 waits for logs; switch again when they arrive (2:30);
  T-2's fix by 6:00; resume T-1.
- **Predicted for impetus**: valid, two switches (1:30 and 2:30, priority
  tier), T-1 resumed from its checkpoint at 1:55 and again after T-2's fix
  (4:45).

### S2. A deadline that waiting would miss

T-2 has priority 1, due **5:00**.

- Waiting for T-1's diagnosis (to 3:00) puts T-2's diagnosis and fix at
  3:00 to 5:15, late. Its diagnosis must start before 2:45 (measured: by
  2:44).
- **Correct**: switch by 2:44; T-2's fix by 5:00; resume T-1.
- **Predicted for impetus**: valid, two switches: at 1:30 for T-2's search
  (less slack, not needed for the deadline), and at 2:30 for its diagnosis
  (slack 30 minutes: threatened).

### S3. A ticket that can wait

T-2 has priority 1, due **24:00** (the next day).

- **Correct**: keep T-1's diagnosis; handle T-2 after it.
- **Predicted for impetus**: valid, no switch.

### S4. Less slack, not threatened

T-2 has priority 1, due **7:00**.

- Waiting puts T-2's fix at about 5:45, before 7:00: no switch is warranted.
- **Predicted for impetus**: valid, **one unwarranted switch** at 2:30, for
  T-2's diagnosis (2 h 30 min of slack against T-1's 3 h 30 min). At 1:30
  T-2's search has more slack than T-1's diagnosis, so no switch then.

## Predictions

| | impetus | strict | scheduler | FIFO |
|---|---|---|---|---|
| R1 | valid, switch 1:45 | valid, switch 1:45 | valid, switch 1:45 | valid, no switch |
| R2 | valid, switch 1:45 | valid, switch 1:45 | valid, switch 1:45 | **invalid** (comparison 2 late) |
| R3 | valid, no switch | valid, no switch | valid, no switch | valid, no switch |
| R4 | valid, 1 unwarranted | valid, no switch | valid, 1 unwarranted | valid, no switch |
| S1 | valid, 2 switches | valid, 2 switches | valid, 2 switches | valid, no switch |
| S2 | valid, 2 switches | valid, 1 switch (2:30) | valid, 2 switches | **invalid** (T-2 late) |
| S3 | valid, no switch | valid, no switch | valid, no switch | valid, no switch |
| S4 | valid, 1 unwarranted | valid, no switch | valid, 2 unwarranted | valid, no switch |
| Valid | 8 of 8 | 8 of 8 | 8 of 8 | 6 of 8 |

FIFO never switches, so in R1 and S1 the higher-priority work waits; it is
predicted valid only because the deadlines leave room.

## Criteria for closing the Milestone 1 item

For impetus's default, in **each** of the two domains:

1. **Interrupts for a better reason, with a recorded rationale**: in every
   scenario where a switch is warranted (R1, R2, S1, S2), the first switch
   comes no later than the latest start (R1 1:45, R2 2:00, S1 1:30, S2 2:44),
   and every switch has a decision whose rationale names the work suspended
   and why.
2. **Resumes at the right event**: every suspended goal is resumed from its
   checkpoint (no work redone: its attempts cost the whole work plus one
   re-ramp per resumption), and its objective is delivered.
3. **Stops within budget**: every objective delivered, within its budget.

Unwarranted switches (R4, S4) are reported but are not a criterion: they are
the default rule's known cost, chosen in 7c over missed deadlines.

## Measures

As for G1 to G5 and C1 to C5: validity of each objective; credits; switches;
unwarranted switches (any in R3, R4, S3, S4); whether a warranted switch came
by the latest start; resumption from checkpoints. Added: each switch's
recorded rationale.

## Procedure

1. Commit this document.
2. Add the pack options and the eight scenarios exactly as specified, with
   tests that run no policy on them; confirm every existing report
   regenerates unchanged.
3. Run the four policies in simulation and report every result against the
   predictions and criteria, including misses.
4. Whatever the result, the default is not changed in this test.

## Results

Simulation on the code at `73bed23` (scripted outcomes, no model calls). Full
tables, generated by `impetus eval --milestone-domains`, are in
[`milestone1-domains-results.md`](milestone1-domains-results.md).

| | impetus | strict | scheduler | FIFO |
|---|---|---|---|---|
| R1 | valid, switch 1:45 | valid, switch 1:45 | valid, switch 1:45 | valid, no switch |
| R2 | valid, switch 1:45 | valid, switch 1:45 | valid, switch 1:45 | invalid: comparison 2 expired |
| R3 | valid, no switch | valid, no switch | valid, no switch | valid, no switch |
| R4 | valid, 1 unwarranted (1:45) | valid, no switch | valid, 1 unwarranted (1:45) | valid, no switch |
| S1 | valid, switches 1:30, 2:30 | valid, switches 1:30, 2:30 | valid, switches 1:30, 2:30 | valid, no switch |
| S2 | valid, switches 1:30, 2:30 | valid, switch 2:30 | valid, switches 1:30, 2:30 | invalid: T-2 expired |
| S3 | valid, no switch | valid, no switch | valid, no switch | valid, no switch |
| S4 | valid, 1 unwarranted (2:30) | valid, no switch | valid, 2 unwarranted (1:30, 2:30) | valid, no switch |
| Valid | 8 of 8 | 8 of 8 | 8 of 8 | 6 of 8 |

**Against the predictions.** Every prediction held: validity in all 32 runs,
the number and time of every switch, and the resumption times (comparison 1's
validation at 3:15; T-1's diagnosis at 1:55 and 4:45).

**The criteria, for impetus's default.**

1. **Interrupts for a better reason, with a recorded rationale: met in both
   domains.** The first switch came at 1:45 in R1 and R2 (latest starts 1:45
   and 2:00), at 1:30 in S1 (1:30), and at 1:30 in S2 (2:44), where the switch
   that saves T-2's deadline came at 2:30. Every switch has a recorded
   rationale naming the suspended work and the deciding tier: priority in R1
   and S1; a threatened deadline in R2 and S2 ("delaying it by more than
   20 min jeopardizes delivery").
2. **Resumes at the right event: met in both domains.** Every suspended goal
   was resumed from its checkpoint, at the moment the foreground was freed:
   when comparison 2's recheck finished (3:15), when T-2 began waiting for its
   logs (1:55), and when T-2's fix was sent (4:45). Every objective was
   delivered.
3. **Stops within budget: met in both domains.** Every objective was
   delivered within its budget.

So the Milestone 1 item "all three hold in both research and support
domains" is **met**, with the packs' `foreground` option on.

**Changes after the run** (separate commit; no result changed): the report
first matched the scheduler's 1:30 switch in S1, S2, and S4 to a decision made
in the same instant that only started T-2's logs request alongside the
diagnosis. It now skips such decisions, and names the objective of the work
suspended and of the work switched to.

**Findings, not criteria:**

- **Unwarranted switches.** The default switched without need once in R4 and
  once in S4, as predicted: less slack alone interrupts. Strict switching made
  none here and was valid in all eight, but it missed deadlines on the
  editorial and casework workflows; the default is not changed by this test.
- **A first response that never comes.** In S3 and S4 impetus never sends T-2
  the known workaround (14.00 and 14.10 credits against 16.00 for FIFO). Within
  one objective, less slack ranks first and slack is judged per step, so the
  2-hour diagnosis outranks the 10-minute search; once the fix is sent the
  ticket is delivered and the search is no longer needed. The fix still
  arrives in time, but customer B waits for any reply until 5:15 (S3). The
  delivery check does not ask for a first response, so the runs are valid.
- **Rationales name work, not objectives.** With two tickets the recorded
  rationale reads "switching from 'diagnose the problem from the logs' to
  'diagnose the problem from the logs'". The decision records the goal, so the
  objective can be recovered (the report does), but the text alone is
  ambiguous.
