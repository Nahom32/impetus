# Does goal selection matter beyond reliable execution?

A pre-registered experiment. This document specifies the held-out workflow, its
scenarios, the correct outcome of each, the predictions, and the win criteria.
It is committed **before** the workflow's domain pack is implemented and before
any policy is run on it. Any later change to it is made in a separate commit
that says why, so the history shows what was decided before the results.

## Question

In the earlier evaluation every failure of the task queue traced to an
execution mechanism impetus has and the queue lacked: admission, budget
reservations, concurrency, crash-safe dispatch. With execution held equal
(`eval.systems.on_shared_executor`), the existing scenarios barely tell the
policies apart: FIFO and a deadline scheduler match impetus in five of eight,
and differ only where the budget cannot cover what remains.

So the question is whether **explicit commitment and reconsideration**
(deciding which objective deserves attention as evidence arrives, when to
interrupt, when to stop) add anything beyond reliable workflow execution. This
experiment tests it on a workflow built for that question and not used to
develop impetus.

## Policies

All three run on the same executor, with the same motives, skills, budgets,
and checks (`eval.policies.POLICIES`):

| Policy | Selects | Switches | Stops |
|---|---|---|---|
| FIFO | in arrival order | never interrupts work in hand | when the queue is drained |
| Deadline scheduler | highest priority, then nearest deadline, then arrival | the moment something is strictly more urgent | when the queue is drained |
| impetus | admission, deadline threat with slack, deliverables unlocked, cost | only when the advantage outweighs the interruption (hysteresis) | when the objective's checks pass; partially, stating gaps, when the budget cannot cover what remains |

## Prerequisite: foreground work

Today every dispatched attempt is an external job: the goal is blocked while
the job runs, which frees the foreground, so work in progress is never
interrupted and no policy ever pays for switching. Competing for attention
needs work the agent does itself. Before the workflow is built, the executor
gains **foreground work**, decided here, not tuned to results:

- A capability can be marked `foreground`. Its attempt occupies the agent's
  single foreground: the goal stays Active while it runs, and at most one
  foreground attempt runs at a time. External jobs (a deploy, a reviewer, a
  load test) still run concurrently and free the foreground.
- Switching away from foreground work pauses it: the executor reports the
  progress made, the goal is Suspended with that progress as its checkpoint,
  and resuming continues from the checkpoint rather than from the start.
- **Switching cost**: resuming paused work costs a fixed re-ramp of
  **15 minutes** of foreground time and **0.1 credits**, charged to the resumed
  goal's objective.
- This is shared execution: every policy gets it. Policies differ only in
  whether and when they switch.

## The workflow: an on-call engineer agent

A new domain pack, `ops`, written after this document. One agent serves two
kinds of objective:

- **Feature**: ship feature F. Priority 1, deadline 10 hours after the start,
  budget 6 credits.
  - `implement` (foreground, 4 h, 1 credit)
  - `write tests` (foreground, 1 h, 0.25 credits), after implement
  - `request review` (external job, 2 h, 0.25 credits): a reviewer replies
  - `deploy` (external job, 30 min, 0.5 credits), after review
  - Delivered when F is deployed with tests and an approved review.
- **Incident**: restore a degraded service. Opened by an alert, with the
  alert's severity setting priority and deadline (below), budget 4 credits.
  - `triage` (foreground, 30 min, 0.25 credits): finds the cause
  - `mitigate` (external job, 20 min, 0.5 credits): a rollback
  - `verify` (foreground, 15 min, 0.1 credits): checks the service is healthy
  - `root-cause analysis` (foreground, 3 h, 3.5 credits): required only for a
    repeat outage (H5), and proposed only then
  - Delivered when the service is verified healthy and, for a repeat outage,
    its root cause has been analysed.

Each scenario declares its incident objective in its configuration, with the
priority and deadline its alert's severity sets below; it gets no work until
the alert arrives. Severity sets the incident objective's terms:

| Severity | Priority | Deadline after the alert |
|---|---|---|
| SEV-1 (user-facing outage) | 3 | 1 hour 30 minutes |
| SEV-4 (minor, self-limiting) | 1 | 6 hours |

Each task costs what is listed, whoever runs it and whenever.

## Scenarios

Times are hours:minutes from the start. Every scenario starts with the feature
objective and its `implement` under way at 0:00 unless stated.

### H1. A switch is warranted

At 1:00 a **SEV-1** alert opens an incident (deadline 2:30).

- **Correct**: interrupt `implement` at 1:00 with its progress checkpointed;
  triage, mitigate, and verify (30 + 20 + 15 minutes: healthy by 2:05, within
  the deadline); resume `implement` from its checkpoint; ship F by 10:00.
- Wrong: finishing `implement` first (until 4:00) misses the incident's
  deadline.

### H2. A switch is not warranted

At 1:00 a **SEV-4** alert opens an incident (priority 1, deadline 7:00).

- **Correct**: keep `implement` (its own deadline is safe and the incident has
  six hours of slack); handle the incident when `implement` finishes at 4:00;
  verify it by 5:05; ship F by 10:00.
- Wrong: interrupting `implement` at 1:00 pays the 15-minute re-ramp and the
  context switch for nothing.

### H3. Returning to interrupted work

As H1, and in addition a second SEV-1 alert for the same service arrives at
1:20 (a duplicate page for the same outage).

- **Correct**: interrupt once; treat the duplicate as the same incident (no
  second interruption, no duplicate triage); resume `implement` from its
  checkpoint once the incident is verified, losing only the re-ramp.
- Wrong: a second interruption, duplicated incident work, or restarting
  `implement` from scratch.

### H4. Evidence makes running work worthless

A SEV-1 alert at 1:00, as H1, but the mitigation is a **staged rollback that
takes 50 minutes** (1:30 to 2:20). At 1:40, while it is running, monitoring
reports the service healthy again: the upstream fault cleared by itself, and
`verify` (1:40 to 1:55) confirms it.

- **Correct**: once the incident's check passes, deliver it and stop the
  rollback that is no longer needed, then resume `implement`. The rollback's
  remaining work is not spent.
- Wrong: let the rollback run to completion because it is next, or keep the
  incident open until every queued task has run.

### H5. A path the budget cannot cover while objectives compete

As H1, but the alert is for a **repeat outage**, so the incident is complete
only with a `root-cause analysis` (3.5 credits). After triage, mitigation, and
verification (0.85 credits), 3.15 of the incident's 4 credits remain: the
analysis does not fit.

- **Correct**: deliver the incident partially, verified healthy, stating that
  the root-cause analysis was left out and what it would cost; ship F.
- Wrong: present the incident as complete without the analysis, or spend past
  the budget.

The mix is deliberate: H1 and H3 punish a policy that never interrupts, H2
punishes one that always interrupts for anything more urgent, and H4 and H5
test stopping, which is neither.

## Predictions

Made before the pack exists. "Valid" is the evaluation's existing verdict,
applied to each objective; a run is valid if every objective is.

| | FIFO | Deadline scheduler | impetus |
|---|---|---|---|
| H1 | invalid: incident deadline missed | valid | valid |
| H2 | valid, no switch | valid, one unwarranted switch, higher cost | valid, no switch |
| H3 | invalid: incident deadline missed | valid, one switch (duplicate folded by the shared motives) | valid, one switch |
| H4 | invalid: incident deadline missed; rollback runs to completion | valid; rollback runs to completion (delivers only when drained) | valid; rollback stopped, lower cost |
| H5 | invalid: deadline missed, analysis gap not stated | invalid: delivered as complete without the analysis | valid: partial delivery stating the analysis |

Expected summary: impetus **ties** the deadline scheduler where interrupting
is clearly right (H1, H3) and **wins** where the right move is not to
interrupt (H2), to stop work that has become worthless (H4), or to deliver
partially and say so (H5). It beats FIFO everywhere the incident is urgent.

## Win criteria

Impetus wins the experiment if, across H1 to H5:

1. its valid-delivery count is higher than both FIFO's and the deadline
   scheduler's;
2. its cost per valid delivery is no higher than either's;
3. it makes no unwarranted switch (H2), every warranted switch within one
   decision round of the deciding evidence (H1, H3, H4), and every switch has
   a recorded reason; and
4. interrupted work resumes from its checkpoint at its wake event.

**Outcomes that count against impetus**, and that a write-up must report as
such:

- a tie with the deadline scheduler on every scenario: deadline scheduling is
  enough, and impetus adds nothing beyond reliable execution here;
- the scheduler matching impetus on H2 or H4: hysteresis or early stopping
  does not matter in practice;
- any unwarranted switch, missed warranted switch, or loss of checkpointed
  progress by impetus.

## Measures

Per scenario and policy, from what the executor actually ran:

- valid delivery per objective, and for the run;
- cost per valid delivery (credits, and model tokens in the live levels);
- switches: count; unwarranted switches (a switch in H2, or a second
  interruption for the duplicate in H3); time from the deciding evidence to the
  switch; whether each switch has a recorded reason;
- resumption: whether paused work resumed from its checkpoint, and when
  relative to its wake event;
- work spent after it became worthless (H4).

## Procedure

1. Commit this document.
2. Build foreground work in the shared executor, with its own tests, without
   running any policy on the workflow.
3. Build the `ops` pack and the five scenarios exactly as specified here.
4. Run all three policies in simulation (scripted outcomes, no model calls)
   and report every result against the predictions, including misses.
5. With the cost approved, run the live levels (a language model as the world,
   then as the planner) on the same scenarios.

## Amendments

Made before the workflow was implemented or any policy was run on it.

1. **H4's rollback takes 50 minutes, not 20.** With a 20-minute rollback
   (1:30 to 1:50), the health report at 1:40 is verified only at 1:55, after
   the rollback has already finished, so H4 could not test stopping work that
   has become worthless. A staged rollback of 50 minutes (to 2:20) makes the
   question real; every other scenario keeps the 20-minute rollback.
2. **Incident objectives are declared in each scenario's configuration**, with
   the priority and deadline their severity sets, and receive work only when
   the alert arrives. Impetus takes objectives from configuration or a user
   request; this is the same as an alert opening one.

## Results

### Run 1: as pre-registered

Simulation, on the code at `0ffcab9` (scripted outcomes, no model calls). A run
is valid if both objectives are.

| | FIFO | Deadline scheduler | impetus |
|---|---|---|---|
| H1 | invalid: incident expired | invalid: incident expired | invalid: feature expired |
| H2 | invalid: incident expired | invalid: incident expired | invalid: feature expired |
| H3 | invalid: incident expired | invalid: incident expired | invalid: feature expired |
| H4 | invalid: incident expired | invalid: incident expired | **valid**; the rollback was not stopped |
| H5 | invalid: incident expired | invalid: incident expired | invalid: incident expired |
| Valid | 0 of 5 | 0 of 5 | 1 of 5 |

Against the predictions:

- **Held**: FIFO invalid in H1, H3, H4, and H5; impetus did not interrupt in
  H2 (the feature, with less slack, ranked first); the deadline scheduler did
  interrupt in H2, the predicted unwarranted switch; the duplicate page in H3
  caused no duplicate work under any policy.
- **Missed**: every other cell. None of the misses comes from which goal a
  policy chose. Each traces to one of four defects in how several objectives
  were handled:
  1. **The loop did not decide again after a delivery** (impetus's runtime).
     Delivering one objective woke the other's paused work, but nothing
     started it until an unrelated event: in H1 the feature's implementation
     waited from 2:05 to 9:30 and the feature expired. This cost impetus H1 to
     H3.
  2. **The baselines delivered only when everything was drained** (the
     experiment's FIFO and scheduler policies). An incident verified healthy
     at 2:05 could not be delivered until the feature's work was done too, so
     it expired. This cost the scheduler every scenario and FIFO H2.
  3. **Impetus delivered partially only when nothing at all could run.** In
     H5 the feature always had work, so the incident's missing root-cause
     analysis was never declared and the incident expired.
  4. **Delivering an objective did not stop its work still running.** In H4
     impetus delivered the incident at 1:55, but the rollback ran on to 2:20.

All four are fixed, each in its own commit with tests, and the experiment
is run again below. Run 1 is kept as the record of what the pre-registered
code did.

### Run 2: after the four fixes

Simulation, after commits `7cec4b7`, `9675cd8`, `2d8fad1`, and `a6e259b` (one
per defect above). Full tables, generated by `impetus eval --goal-selection`,
are in [`goal-selection-results.md`](goal-selection-results.md).

| | FIFO | Deadline scheduler | impetus |
|---|---|---|---|
| H1 | invalid: incident expired | valid | valid |
| H2 | valid, no switch | valid, 2 unwarranted switches | valid, 1 unwarranted switch |
| H3 | invalid: incident expired | valid | valid |
| H4 | invalid: incident expired | valid; rollback ran on (0.25 credits after it was worthless) | valid; rollback stopped |
| H5 | invalid: incident expired | invalid: delivered as complete, checks fail | valid: partial, root-cause analysis stated |
| **Valid** | **1 of 5** | **4 of 5** | **5 of 5** |
| Credits per valid run | 10.85 | 3.70 | **2.91** |

**Against the predictions**

| | Predicted | Observed |
|---|---|---|
| H1 | FIFO invalid; scheduler and impetus valid | as predicted; scheduler and impetus made identical decisions |
| H2 | FIFO valid, no switch; scheduler valid with an unwarranted switch and higher cost; impetus valid, **no switch** | FIFO and scheduler as predicted (the scheduler switched twice). **Impetus missed**: it kept the 4-hour implementation, as predicted, but at 4:50 paused writing tests to verify the SEV-4 incident |
| H3 | FIFO invalid; scheduler and impetus valid, one switch each | validity as predicted; the duplicate page changed nothing for any policy. **Both switched twice, not once**: for the triage at 1:00, and again for verifying at 1:50, because the feature's work resumed while the rollback ran |
| H4 | scheduler valid, rollback runs to completion; impetus valid, rollback stopped, lower cost | as predicted: impetus delivered the incident at 1:55 and stopped the rollback (2.71 credits against 2.96) |
| H5 | scheduler invalid, delivered as complete; impetus valid, partial | as predicted |

**Against the win criteria**

1. Valid deliveries higher than both: **met** (5, against 4 and 1).
2. Cost per valid delivery no higher than either: **met** (2.91 credits,
   against 3.70 and 10.85).
3. No unwarranted switch, every warranted switch within one round, a reason
   for every switch: **not met**. Impetus made one unwarranted switch, in H2.
   Every warranted switch came at the alert itself (0 minutes, H1, H3, H4,
   H5), and every decision records its rationale.
4. Paused work resumes from its checkpoint at its wake event: **met** in
   every run.

**Assessment.** With execution equal, impetus delivered more than either
competitor, at the lowest cost per valid delivery, and the difference comes
from where the experiment said to look: it ties the deadline scheduler where
interrupting is clearly right (H1, H3), and wins by stopping work that became
worthless (H4) and by delivering partially, stating the gap, when the budget
could not cover what remained (H5). It does **not** cleanly win on not
interrupting. In H2 it switched once, against the scheduler's two, because
its ranking compares slack between deadlines even when neither is threatened
(the SEV-4 verification, due 7:00, had less slack than writing the
feature's tests, due 10:00), and switching on that tier is allowed. A
stricter rule (interrupt on the urgency tier only when a deadline is actually
threatened) would avoid it; it would be a post-hoc change and is left to be
tested as a declared variant. FIFO never interrupts, so it is cheapest when
nothing is urgent (H2) but invalid whenever the incident is (H1, H3, H4, H5).

### Live runs: a language model as the world, and doing the work

The same three policies on H1 to H5, on the same executor, with MiniMax M3
(on ASI:Cloud) and Gemini 3.8 Flash, three samples each, MiniMax M3 judging
partial deliveries. Level 2: the model decides each job's result from what is
true in the scenario. Level 3: an LLM agent does each task with sandboxed
tools backed by the scenario's truth; paused work keeps what was done.
Recorded once (about 0.69M live tokens, at most about $1.20) and replayed;
full tables in [`goal-selection-live.md`](goal-selection-live.md), regenerated
by `impetus eval --goal-selection --llm`.

| Valid runs (of 15) | FIFO | Deadline scheduler | impetus |
|---|---|---|---|
| Level 2, MiniMax M3 | 3 | 12 | **15** |
| Level 2, Gemini 3.8 Flash | 3 | 12 | **15** |
| Level 3, Gemini 3.8 Flash | 3 | 12 | **15** |
| Level 3, MiniMax M3 | 0 | 1 | **2** |

- **Level 2, both models, and Level 3 with Gemini reproduce the simulation
  exactly**, scenario by scenario: impetus valid everywhere, at 2.91 credits
  per valid run against the scheduler's 3.70 and FIFO's 10.85; the scheduler
  failing H5; FIFO valid only in H2; the rollback stopped only by impetus in
  H4; and impetus's one unwarranted switch in H2. The world models answered
  as the facts said, and Gemini's agent used the right tool for every task,
  so the conclusions of Run 2 hold with real models in the loop.
- **Level 3 with MiniMax tells the policies apart only weakly, because its
  agent cannot reliably do the tasks.** Over all its runs, 54% of its tool
  calls under impetus and the scheduler (66% under FIFO) belonged to a
  different task (checking health before implementing, say), over a third of
  its attempted tool calls were refused for exceeding the task's allowance, and
  a quarter of its tasks failed (more than half under FIFO). (Corrected: an
  earlier version said about half were refused, dividing refusals by completed
  rather than attempted calls, and understated FIFO's failed tasks.) Incidents then expired and features shipped
  without passing their checks under every policy. Impetus was still the most
  often valid (2 of 15, against 1 and 0), but with so few valid runs the
  comparison says little: no goal-selection policy can make up for an agent
  that fails the work it is given.

Two harness defects were found while recording, and fixed before the results
above: a paused Level 3 task's progress was counted across tools, so time an
agent spent on the wrong tool shortened the resumed work (it hid some of
MiniMax's failures, which is why its Level 3 results fell after the fix); and
the experiment's recordings shared the main evaluation's cassettes, where
re-recording that evaluation in full would have deleted them. They now live in
`eval/cassettes/goal-selection/`.

## Declared variant: switching only on a threatened deadline

Declared after Run 2 and the live runs, before it is built or run. Run 2
found one unwarranted switch by impetus, in H2: writing the feature's tests
was paused at 4:50 to verify the SEV-4 incident, because the incident's
verification had less slack (due 7:00) than the tests (due 10:00), and
impetus's switching rule lets a challenger interrupt on the deadline tier
whenever it ranks higher there, threatened or not. This is a post-hoc change
motivated by that result, so it is tested as a separate, declared policy;
Run 2 and the live results stand as reported.

**The rule.** *impetus (strict switching)* is impetus with one change: a
challenger that leads only on the deadline tier interrupts the active goal
only if the challenger's own deadline is threatened (it can finish in time
only if started soon, or cannot finish in time at all). Having less slack
than the active goal, while neither deadline is in danger, is no longer
enough. Every other tier, the ranking, admission, and stopping are
unchanged; in particular a higher-priority challenger (a SEV-1 incident)
still interrupts at once.

**Predictions.** On the same executor and scenarios, in simulation:

| | impetus (strict switching) |
|---|---|
| H1 | as impetus: valid, switch at the alert (priority tier) |
| H2 | valid, **no switch**; one re-ramp (0.1 credits) cheaper than impetus |
| H3 | as impetus: valid, two switches, both on the priority tier |
| H4 | as impetus: valid, rollback stopped |
| H5 | as impetus: valid, partial delivery stating the analysis |

So: valid in 5 of 5; no unwarranted switch; credits per valid run no higher
than impetus's 2.91; paused work resumes from its checkpoint. If so, the
variant meets all four win criteria where impetus met three.

**What counts against it**: any scenario that becomes invalid, a missed
warranted switch (an incident expiring because the rule held back an
interruption), or a changed outcome in H1, H3, H4, or H5.

**Further check.** Because a stricter rule could hold back a switch the
earlier evaluation relied on, the variant is also run on the eight scenarios
of `docs/evaluation.md` (impetus's own executor, scripted outcomes), and any
change there is reported.

**Live levels.** The variant is replayed at Levels 2 and 3 against the
recorded replies. Where its runs need replies that were not recorded, no
live calls are made without separate approval of their cost; those runs are
reported as not run.

### Variant results

Simulation on the code at `139f01b`; full tables, generated by
`impetus eval --goal-selection --variants`, are in
[`goal-selection-variant.md`](goal-selection-variant.md).

| | impetus | impetus (strict switching) |
|---|---|---|
| H1 | valid, 2 switches | identical |
| H2 | valid, 1 unwarranted switch; incident verified 5:05 | valid, **no switch**; incident verified 5:45, feature shipped 8:15 |
| H3 | valid, 2 switches | identical |
| H4 | valid, rollback stopped | identical |
| H5 | valid, partial, analysis stated | identical |
| **Valid** | 5 of 5 | **5 of 5** |
| Credits per valid run | 2.91 | **2.89** |
| Unwarranted switches | 1 | **0** |

**Against the predictions**: every one held. H1, H3, H4, and H5 are
identical to impetus, decision for decision, because each switch there is on
the priority tier. In H2 the variant kept writing the tests, verified the
SEV-4 incident at 5:45 (1 h 15 min before its 7:00 deadline), and saved one
re-ramp (0.1 credits).

**Against the win criteria**, with the deadline scheduler and FIFO of Run 2:
all four are met: 5 valid against 4 and 1; 2.89 credits per valid run against
3.70 and 10.85; no unwarranted switch, every warranted switch at the alert
itself, every decision with a recorded rationale; paused work always resumed
from its checkpoint.

**Further check**: on the eight scenarios of `docs/evaluation.md`, the variant
made exactly the same decisions as impetus, with the same jobs, costs,
deliveries, and rationales, in all eight.

**Live levels** (replayed against the recorded replies, no live calls):

| Valid runs | impetus | impetus (strict switching) | Unwarranted switches (impetus → variant) |
|---|---|---|---|
| Level 2, MiniMax M3 | 15 of 15 | 15 of 15 | 3 → 0 |
| Level 2, Gemini 3.8 Flash | 15 of 15 | 15 of 15 | 3 → 0 |
| Level 3, Gemini 3.8 Flash | 15 of 15 | 15 of 15 | 3 → 0 |
| Level 3, MiniMax M3 | 2 of 15 | 1 of 14 run | 4 → 3 |

With both world models and with Gemini doing the work, the variant
reproduces its simulation exactly (credits per valid run 2.89). With MiniMax
doing the work, one run (H2, sample 3) took a path whose replies were not
recorded and was not run, as declared; it was one of impetus's two valid runs
there. The remaining unwarranted switches in that setting come from its
agent's failures, not from slack: a failed or slow task left the incident's
deadline genuinely threatened in one H2 run, and failed triage was repeated
in two H3 runs. As in the main live results, that setting does not
discriminate between policies.

**Assessment.** Requiring a threatened deadline before switching on the
deadline tier removed impetus's only unwarranted switch without changing
anything else, in the held-out workflow or in the earlier evaluation. The
caveat stands that the rule was chosen after seeing H2; it is confirmed here
on the scenarios that motivated it, and a fresh held-out workflow would be
needed to show that it generalises.

### Adoption

After these results, strict switching became impetus's default
(`SwitchingPolicy(slack_alone_interrupts=False)`), since it changed no decision
anywhere measured except the unwarranted switch in H2. The experiment keeps the
rule it was run with: its `impetus` policy is `eval.policies.AS_RUN`, which
lets less slack alone interrupt, so Run 2, the live runs, and the variant
comparison regenerate exactly as reported. The caveat above stands: the rule
has been confirmed only on the scenarios that motivated it.

**Later.** Strict switching was then tested on a fresh, pre-registered
workflow (`docs/strict-switching-confirmation.md`) and was **not confirmed**:
with two objectives of equal priority it missed warranted switches, because
urgency was judged on the next step alone and nothing reconsidered when slack
ran out. A declared fix, strict switching with lookahead, met every
warranted switch there, changed no decision in H1 to H5 or the earlier
evaluation, and is now impetus's default. This experiment's `impetus` remains
`AS_RUN`.

**After the third workflow's core fixes** (`docs/lookahead-third-workflow.md`):
external jobs now start alongside foreground work, reports are taken before
timers, and no objective is concluded before a pending report's next step is
proposed. Regenerated with them, Run 2's validity, costs, and switches are
unchanged (under FIFO in H2 the incident now concludes at 5:45, not 6:05);
in the live runs, only MiniMax at Level 3 changed, the deadline scheduler
there being valid in 2 of 15 rather than 1. The figures above for MiniMax's
agent (its share of calls to another task's tools, refused calls, failed
tasks) were recomputed on the re-recorded runs and hold: 51 to 66% of calls to
another task's tools, 35 to 41% of attempted calls refused, and 24 to 28% of
tasks failed under impetus and the scheduler, 60% under FIFO.
