# A Level 3 agent host that scopes tools to the task

A pre-registered test. Committed **before** the host is changed and before
anything is recorded with the change; any later change is made in a separate
commit that says why.

## Question

The last open Milestone 1 criterion asks that interruption, resumption, and
stopping within budget hold in the LLM-based evaluation, not only in
simulation. In the goal-selection experiment (`docs/goal-selection-experiment.md`)
they hold at Level 2 with both models and at Level 3 with Gemini 3.8 Flash
(impetus valid in 15 of 15), but at Level 3 with MiniMax M3 every policy fails
most runs (impetus 2 of 15, the scheduler 2, FIFO 0), so nothing can be said.

This test asks whether that failure comes from the **agent host** rather than
from the model's ability to do the work, and whether a host that a real
harness would plausibly provide lets MiniMax's agent do the tasks, so that the
criteria can be judged at Level 3 with both models.

## Diagnosis, from the recorded runs

Replaying the recorded MiniMax Level 3 runs (`eval/cassettes/goal-selection/`)
and classifying every task the agent was given:

| | impetus | scheduler | FIFO |
|---|---|---|---|
| Tasks | 158 | 174 | 78 |
| Tool calls made | 207 | 224 | 90 |
| ... to another task's tool | 112 (54%) | 115 (51%) | 59 (66%) |
| Tool calls refused (allowance) | 117 | 121 | 63 |
| ... of the task's own tool | 78 | 77 | 54 |
| Tasks whose first call was another task's tool | 54 | 72 | 31 |
| Tasks failed | 45 | 42 | 47 |
| ... by a malformed reply | 23 | 16 | 24 |

Two causes account for most failures:

1. **Every tool in the domain is offered for every task.** The brief says
   `Use: implement`, but the tool list also holds `check_health`, `triage`,
   `rollback`, and the rest. MiniMax's agent often calls a cheap unrelated
   tool first ("I'll check the checkout health first…"). A task's allowance
   covers its own work, so the task's own tool is then refused.
2. **One malformed reply fails the task.** A reply that is prose without a
   JSON action, empty, or a broken object ends the task at once as failed,
   with no chance to correct it. About half the failed tasks end this way.

Gemini's agent called the right tool for every task, so neither cause
affected it.

## The change, opt-in

Two `PlannerHost` options, both off by default:

| Option | Effect |
|---|---|
| `scoped` | Each `Tool` names the capability it serves. A task is offered only the tools serving its brief's capability (all tools, if none serves it), and a call to any other tool is answered "no such tool" and costs nothing |
| `reprompt` | A reply with no readable action is answered "Error: reply with a single JSON object…" and the loop continues, using a turn, instead of failing the task. Such replies are still counted as malformed |

Everything else stays: the same six turns per task, the same allowance and
refusals, the same tools, costs, durations, judge, and scenarios. The ops
tools declare their capabilities (`rollback` serves `mitigate`,
`check_health` serves `verify`, the others their own names).

Both options are what a harness would do anyway: a harness exposes the tools
of the capability it was asked to use, and asks again when a reply cannot be
parsed. Neither tells the agent how to do its task.

**Break condition**: with the options off, every existing report and replay
(the main and goal-selection LLM evaluations, both levels, both models) must
regenerate unchanged; otherwise the change is wrong and is reverted.

## Procedure

1. Commit this document.
2. Add the two options, with tests that make no live calls; enable them only
   through a new CLI flag, `impetus eval --goal-selection --llm --host scoped`,
   which records to `eval/cassettes/goal-selection-scoped/` and reports to
   `docs/goal-selection-live-scoped.md`. Confirm the break condition.
3. Record Level 3 only, with MiniMax M3 and Gemini 3.8 Flash, 3 samples, the
   three policies (impetus as run, the deadline scheduler, FIFO), MiniMax M3
   judging partial deliveries, as before. Expected cost: under 1.2M live
   tokens (the earlier recording of both levels used 1.1M for MiniMax and
   0.4M for Gemini).
4. Report every result against the predictions and criteria, including
   misses. Whatever the result, the default host is not changed in this test.

## Predictions

| | MiniMax M3, scoped host | Gemini 3.8 Flash, scoped host |
|---|---|---|
| Calls to another task's tool | 0 (by construction) | 0 |
| Tasks failed | under 10% under every policy | as before: under 5% |
| impetus valid | at least 12 of 15 | 15 of 15 |
| scheduler valid | at most impetus; fails H5 | 12 of 15 (fails H5) |
| FIFO valid | at most 3 of 15 | 3 of 15 (only H2) |

The Gemini column is a check that the change does not hurt an agent that
already did the work: if Gemini's results get worse, the change is wrong.

## Criteria for closing the Milestone 1 item

For impetus at Level 3 with **MiniMax M3** on the scoped host, over the
fifteen runs (5 scenarios, 3 samples):

1. **Enough valid runs to judge**: impetus valid in at least 12 of 15.
2. **Interrupts for a better reason, with a recorded rationale**: in every
   run of H1, H3, H4, and H5, the first switch comes at the alert (1:00), as
   in simulation, with a recorded rationale.
3. **Resumes at the right event**: every paused task is resumed from its
   checkpoint.
4. **Stops within budget**: no objective over its budget; partial deliveries
   state their gap.

And for Gemini 3.8 Flash on the scoped host, criteria 2 to 4 still hold, with
impetus valid in 15 of 15.

If criterion 1 fails, the item stays open and the report says which failures
remain and why.

## Measures

As for the goal-selection experiment: validity, credits, switches,
unwarranted switches, alert-to-switch time, resumption from checkpoints, and
H4's spend after the rollback became worthless. Added, for the agent: tool
calls, calls to another task's tool, refused calls, malformed replies, and
failed tasks, per policy.

## Results

Recorded on the code at `1aeb66c`: Level 3 only, MiniMax M3 and Gemini 3.8
Flash, 3 samples, MiniMax M3 judging. 289 live calls, about 0.6M live tokens
(407k MiniMax, 192k Gemini, counting replies reused within the run), within
the declared 1.2M. Replies are in `eval/cassettes/goal-selection-scoped/`;
the report, generated by `impetus eval --goal-selection --llm --host scoped
--levels 3`, is [`goal-selection-live-scoped.md`](goal-selection-live-scoped.md)
and replays identically with no live calls.

| | MiniMax, as run | MiniMax, scoped | Gemini, as run | Gemini, scoped |
|---|---|---|---|---|
| impetus valid | 2 of 15 | **15 of 15** | 15 of 15 | 15 of 15 |
| scheduler valid | 2 of 15 | 12 of 15 (fails H5) | 12 of 15 | 12 of 15 (fails H5) |
| FIFO valid | 0 of 15 | 3 of 15 (only H2) | 3 of 15 | 3 of 15 (only H2) |
| Failed tasks (impetus) | 45 of 158 (28%) | 0 of 132 | - | 0 of 132 |
| Calls to another task's tool (impetus) | 112 of 207 | 0 | - | 0 |
| Refused calls (impetus) | 117 | 1 | - | 0 |
| Malformed replies (impetus) | 23 | 14, all answered and recovered | - | 0 |

**Against the predictions.** Every prediction held:

- No call to another task's tool, with either model, under any policy.
- MiniMax failed no task under any policy (predicted under 10%), and Gemini
  none (under 5%).
- MiniMax: impetus valid in 15 of 15 (predicted at least 12), the scheduler
  in 12 (at most impetus, failing H5), FIFO in 3 (at most 3).
- Gemini: 15, 12, and 3 of 15, as before.

With both models the scoped host reproduces the simulation exactly, policy by
policy: the same valid runs, credits per valid run (impetus 2.91, the
scheduler 3.70, FIFO 10.85), switches, and unwarranted switches (impetus 3,
the scheduler 6, all in H2), and the rollback stopped only by impetus in H4.

**The criteria, for impetus at Level 3 with MiniMax M3.**

1. **Enough valid runs to judge: met** (15 of 15).
2. **Interrupts for a better reason, with a recorded rationale: met.** In
   every run of H1, H3, H4, and H5 the first switch came at the alert itself
   (0 minutes after it), as in simulation.
3. **Resumes at the right event: met.** Every paused task resumed from its
   checkpoint, in every run.
4. **Stops within budget: met.** No objective went over its budget; in H5
   the incident was delivered partially, the missing root-cause analysis
   stated, and the judge found it right in every sample.

For Gemini 3.8 Flash on the scoped host, criteria 2 to 4 hold, with impetus
valid in 15 of 15. So the Milestone 1 item "all of the above hold in the
LLM-based evaluation" is **met**, with the scoped host at Level 3.

**What this says.** MiniMax's failures at Level 3 came from the host, not
from its ability to do each task: offered only the task's tools, it called
the right tool every time, and the 14 replies it could not be read from
were each recovered by one reprompt. The as-run results stay as recorded and
reported; the host's default is not changed by this test.

**Not tested here.** The main LLM evaluation's Level 3 (research and support,
`docs/llm-evaluation.md`) still runs on the as-run host; the research and
support tools do not yet name their capabilities.
