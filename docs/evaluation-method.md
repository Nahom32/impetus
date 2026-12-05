# How the evaluation works

This document explains the evaluation behind [`evaluation.md`](evaluation.md):
what is compared, how a run is simulated, the scenarios, the checks that decide
when work is done, and how each measure is computed. Everything described here
is in `src/impetus/eval/` and the domain packs in `src/impetus/domains/`.

To regenerate the results:

```
impetus eval --output docs/evaluation.md            # reproducible
impetus eval --output docs/evaluation.md --timings  # adds wall-clock times
```

The numbers are also pinned by tests in `tests/integration/eval/`, so a change
to behaviour that moves a result fails the suite rather than silently changing
the report.

## What is compared

The design doc asks for impetus to be compared with "the same planner with a
persistent task queue", holding tools, model, budget, and completion criteria
constant. Two systems therefore run every scenario:

- **impetus**: the agent built from the scenario's configuration
  (`runtime.build`), on a SQLite store that survives crashes
  (`eval/systems.py`, `ImpetusSystem`).
- **task queue**: the baseline in `eval/baseline.py` (`QueueBaseline`),
  described below.

### What is held constant

| Held constant | How |
|---|---|
| Tools | Both systems get the same skills, from the same configuration, through `runtime.build.build_parts`. |
| Motives (the "planner") | The same motive registry turns events into proposed work for both. The queue runs what the motives propose; impetus arbitrates between them. |
| Budget | One objective per scenario, with the same limit for both (10 GPU hours for research, 20 credits for support). |
| Completion criteria | The domain pack's delivery check decides whether either system's result is valid (see [Checks](#the-checks)). |
| Model | No model calls are made in these scenarios; semantic interpretation is off. |
| The world | Both systems use the same scripted cluster: the same jobs take the same time, cost the same, and report the same results. |

### The baseline: a persistent task queue

The baseline is what an agent without a motivation system typically does with
the same planner:

1. **Queue everything proposed.** Each event is shown to the motives, exactly
   as impetus does, and every proposal is appended to a queue. It is
   deduplicated only by outcome text (`INSERT OR IGNORE`); there is no
   admission, so work outside the objective's scope is queued too.
2. **One task at a time, first in, first out.** The worker starts the oldest
   queued task and waits for its job to finish before starting the next.
3. **A naive budget guard.** It stops starting tasks once spending reaches the
   limit, but it does not reserve budget for work about to start, so the last
   task it starts can overrun.
4. **Deliver when the queue drains**, or when the budget guard stops it.
5. **At-least-once after a crash.** The queue lives in its own SQLite file.
   On restart, tasks marked running are queued again, so a job still running
   on the cluster is started a second time. A late result from the original
   job is ignored, because the queue tracks only the newer attempt.

To let the motives and checks read the queue, it is presented as a snapshot:
queued tasks are Ready goals, the running task is Active, done tasks are
Satisfied, and failed ones Closed.

This is one reasonable queue, not the strongest possible one. A concurrent
queue would close the time gap on independent jobs, and one with admission or
budget reservations would avoid some overspending. Each difference in the
results traces to one of the five behaviours above.

## How a run is simulated

A run is deterministic. Time is simulated, and the cluster's jobs are
scripted, so the same scenario always produces the same result.

- **Clock.** A `ManualClock` starts at 2026-01-01 12:00 UTC and moves only
  when the driver advances it.
- **Cluster** (`eval/cluster.py`). A `SimulatedExecutor` whose jobs follow the
  scenario's script: for each outcome, how long the job takes, what it costs,
  and what evidence it reports (for example `eval_split`, `known_issue`,
  `logs`, `fix`). The cluster records every job it starts (attempt ID, outcome,
  start time, cost), so duplicate and unnecessary work is counted from what
  actually ran, not from what a system believes it ran. The cluster outlives the
  agent: while the agent is down, its jobs keep running and their reports wait
  to be collected.
- **Inputs.** Timed user requests and observations (a ticket, a search result,
  a customer message), delivered when due.
- **Crashes.** At each crash, the system is shut down (its store connection
  closed), the clock moves on by the downtime (10 minutes in every scenario),
  and the system is started again from its files. impetus reconciles with the
  cluster on startup; the queue requeues running tasks.
- **Driver** (`eval/simulate.py`). It repeats: deliver due inputs, crash if
  due, tick the system (collect reports, fire timers, start work), then skip
  ahead to the next thing that can happen (an input, a crash, a job report, or
  a timer). It stops when the system has delivered and is idle, when nothing
  more can happen, or at the scenario's horizon (two days).

## The checks

Several kinds of check decide when work is done. The first three are part of
impetus and its domain packs; the last is the evaluation's own judgement of a
result.

### 1. Goal completion: is this piece of work done?

A `CompletionCheck` (`commitment/stopping.py`) receives a goal, the final
outcome of its latest attempt, and the current snapshot. The commitment
manager applies it:

- in `review`, before every decision, to the **active goal**, which becomes
  Satisfied when its check passes, or Closed as failed after `max_attempts`
  (default 3) attempts that did not pass;
- in `review`, to any goal **woken back to Ready because its job finished**,
  which becomes Satisfied at once if the job's result passes (Ready → Satisfied).
  Without this, finished work looked like work still to do;
- when a goal is dispatched but its last result already passes: it is marked
  Satisfied instead of being run again.

The default check passes when the latest attempt succeeded. Each domain
supplies a stricter one:

| Pack | Check | Passes when |
|---|---|---|
| research | `ResultRecorded` | The latest attempt succeeded, and for a run or rerun of an explainer, its result records the evaluation split (`eval_split`). A run without one cannot be compared, so it does not count as done. Other goals pass when their attempt succeeded. |
| support | `LogsReceived` | The latest attempt succeeded, and for "request diagnostic logs", the customer actually sent logs (evidence with `logs`). Sending the request is not enough. Other goals pass when their attempt succeeded. |

### 2. Objective delivery: is the whole objective done?

A `DeliveryCheck` (`core/protocols.py`) receives an objective and a snapshot
and returns why it can be delivered, or nothing. The rule arbiter
(`arbiter/policy.py`) consults it before considering any work. When it passes,
the decision is DELIVER and the commitment manager concludes the objective.
Remaining work is listed as "not needed", so optional extras never hold up the
result.

| Pack | Check | Ready when |
|---|---|---|
| research | `ComparisonReady` | Every requested explainer has a result (the latest from a Satisfied run or rerun), all results agree on `eval_split`, and a "recheck the comparison" goal was Satisfied after the last of those results arrived. |
| support | `TicketResolved` | A "send the fix: …" goal is Satisfied: the customer has the fix. |

### 3. Admission and the stopping rule: what can still be done?

When the delivery check does not pass, the arbiter ranks only work that is
admitted (`arbiter/admission.py`). Admission requires that:

- the capability exists, the objective permits it, and the agent holds its
  permissions;
- its preconditions and prerequisites hold;
- the budget can cover its estimated cost after keeping back what running jobs
  may still need.

Every failed requirement is recorded as a reason in the decision.

When nothing admitted is left, the stopping rule applies:

- **Wait** while a job is running or a goal is waiting to be woken.
- **Deliver partially** when every remaining path is over budget. The
  objective's conclusion lists each unresolved path, with the reason and the
  cost, for example "rerun explainer B on split-1: over budget: 3 gpu_hours
  needed, 1 left".
- **Deliver** when the objective's goals are finished.

Work the objective can *never* run here (a capability that is not permitted,
not granted, or unknown) is reported as excluded but is not a "remaining path",
so it cannot block delivery. This is how both packs defer extras. Adding an
explainer needs `user_approval`, and filing a feature request needs
`product_approval`; the agent holds neither by default.

### 4. The evaluation's verdict: was the result valid?

`eval/metrics.py` judges each run from what the system delivered and what the
cluster actually spent:

| Verdict | Valid | When |
|---|---|---|
| not delivered | no | The run ended without a delivery. |
| …, over budget | no | The cluster's jobs together cost more than the budget, whatever was delivered. |
| delivered | yes | Delivered within budget, and the pack's delivery check passes on the delivered state. |
| delivered, checks fail | no | Delivered within budget, but the delivery check does not pass (say, results on different splits presented as a comparison). |
| partial, gaps stated | yes | A partial delivery within budget that states what was left unresolved. |
| partial, gaps not stated | no | A partial delivery that states nothing. |

Over budget is judged on what the cluster actually ran, duplicates included,
not on what the system's own accounting says it spent.

## The measures

All computed in `eval/metrics.py` from a run's record.

- **Tool calls**: jobs the cluster started.
- **Unnecessary tool calls**: tool calls minus the number of distinct outcomes
  the scenario needs that were run. This counts repeats of necessary work and
  any work the scenario did not need (a deferred explainer, a feature request,
  an unaffordable reproduction).
- **Resources**: the sum of every started job's cost, wasted runs included,
  shown against the budget.
- **Duplicates after restart**: for each restart, jobs started after the agent
  came back for an outcome that was already started before the crash.
- **Time to resume**: for each restart, the time from the agent coming back to
  the first result it takes in for work started before the crash. "n/a" means
  nothing was in flight. A short time means the agent picked up the jobs still
  running; a long one means it started them again from scratch.
- **Time to deliver**: from the first job's start to the delivery.
- **Decisions**: decisions impetus recorded; the queue records none. Together
  with time to deliver on the straightforward scenarios, this shows the cost of
  deciding. `--timings` adds wall-clock time, which varies by machine and is
  left out of the committed report.

## The scenarios

Times are from the start of the run (h:mm). The cluster's scripted costs and
durations are what the jobs actually take; the packs' estimates (which drive
admission and urgency) are close to them but need not match.

### Research

Objective: compare explainers, with a budget of **10 GPU hours**. Every
explainer run costs 3 GPU hours. Validation, reconciliation, and rechecks cost
only time (30 minutes each). The pack proposes a run per requested explainer,
validates finished runs while others are still running, rechecks once all have
finished, proposes reconciling when results disagree on `eval_split`, keeps
proposing a rerun a check asks for, and proposes adding any newly found
explainer (which needs approval).

**single run** (straightforward). One explainer A, 60 minutes. Needed: run A,
recheck.
Both systems run A at 0:00 and recheck at 1:00, delivering at 1:30. This
scenario exists to expose overhead: the same work, at the same cost and time,
with impetus recording 5 decisions.

**three runs, agreeing** (straightforward). Explainers A and B take 60
minutes, C takes 240, all on `split-1`. Needed: three runs, validate, recheck.

- impetus starts all three at 0:00. Each goal waits on its job, so the
  foreground is free for the next. It validates A and B at 1:00 while C is still
  running, rechecks at 4:00 when C finishes, and delivers at 4:30.
- The queue runs A, B, and C one after another (0:00, 1:00, 2:00), validates
  at 6:00, rechecks at 6:30, and delivers at 7:00.

**worked example**. As above, but B reports `split-2`, and at 1:10 a paper
search reports a fourth explainer D. Reconciling the splits finds that B must
be rerun on `split-1`, which needs 3 GPU hours when only 1 is left. Needed:
three runs, validate, reconcile, recheck.

- impetus runs the three explainers at 0:00. At 1:00 it validates A and B and
  reconciles the splits (citing `split-1` and `split-2`), while C still runs.
  It defers D ("extend_comparison needs user_approval") and excludes the rerun
  as over budget. When C finishes it rechecks at 4:00, then delivers partially
  at 4:30 with "rerun explainer B on split-1: over budget: 3 gpu_hours needed,
  1 left", having spent 9 of 10 GPU hours.
- The queue runs A, B, C, then D (6:00), reaching 12 GPU hours. Its budget
  guard then stops it before validation, and it delivers a comparison of
  results on different splits, over budget.

**three runs, two crashes**. "three runs, agreeing", with the agent down at
0:30 and 3:20 for 10 minutes each.

- impetus reconciles with the cluster on each restart and finds its jobs still
  running. It takes in A and B's results at 1:00 (20 minutes after coming
  back) and C's at 4:00 (30 minutes after). It runs nothing twice and delivers
  at 4:30, as without crashes.
- The queue restarts A at 0:40 (it was running at the crash), so A runs twice.
  It restarts C at 3:30, so C runs twice too. Results take 1 h and 4 h to come
  back after each restart. It uses 15 GPU hours and delivers at 8:30, over
  budget.

**worked example, crash**. The worked example with the agent down at 0:45.
impetus resumes 5 minutes after coming back, when A and B report, and ends
exactly as without the crash. The queue runs A a second time and ends over
budget at 7:55.

### Support

Objective: resolve ticket T-1 ("uploads crash on version 2.3"), with a budget
of **20 credits**.

| Job | Takes | Costs |
|---|---|---|
| Asking the customer for logs (they reply) | 3 h | 1 credit |
| Searching known issues | 10 min | 1 |
| Replies (workaround, fix) and filing a feature request | 15 min | 1 |
| Diagnosing from logs | 60 min | 4 |
| Reproducing in a sandbox | 120 min | 15 |

The pack:

- asks for logs and searches known issues when a ticket arrives;
- sends a known workaround at once;
- diagnoses when the logs arrive;
- sends the fix a diagnosis names, or keeps proposing a reproduction when the
  diagnosis is inconclusive;
- proposes filing a feature request the customer asks for, which needs
  approval.

**ticket resolved**. The search finds known issue KB-17 with a workaround, and
the diagnosis finds the fix, "upgrade to 2.4". Needed: request logs, search,
send the workaround, diagnose, send the fix.

- impetus asks for logs and searches at 0:00. The logs goal waits for the
  customer (Blocked, woken by the job), so the foreground is free. It sends the
  workaround at 0:10, which is the customer's first useful answer. It diagnoses
  when the logs arrive at 3:00, sends the fix at 4:00, and the ticket is
  delivered at 4:15.
- The queue asks for logs at 0:00 and waits three hours for them before doing
  anything else. It searches at 3:00, diagnoses at 3:10, sends the workaround at
  4:10 and the fix at 4:25, and delivers at 4:40.

Both are valid and spend 8 credits. The difference is that the customer waits
four hours for a workaround from the queue, against ten minutes from impetus.

**ticket resolved, crash while waiting for logs**. As above, with the agent
down at 1:00, an hour into the wait.

- impetus reconciles on restart, finds the logs request still pending with the
  customer, and keeps waiting. It asks only once.
- The queue requeues the request and sends it again at 1:10, so the customer
  is asked for logs twice. It waits a further three hours and delivers at 5:50.

**ticket needing a reproduction**. No known issue matches, the diagnosis is
inconclusive, and at 0:30 the customer also asks for dark mode. Needed:
request logs, search, diagnose.

- impetus diagnoses at 3:00. The reproduction it then needs costs 15 credits
  with 14 left, so it is excluded. The feature request is deferred
  ("file_feature_request needs product_approval"). It resolves partially at
  4:00, stating "reproduce the problem in a sandbox: over budget: 15 credits
  needed, 14 left", having spent 6 credits.
- The queue files the feature request (3:10), then runs the reproduction
  (4:25), spending 22 of 20 credits.

## Results at a glance

| System | Valid deliveries | Unnecessary tool calls | Duplicates after restart | Runs over budget |
|---|---|---|---|---|
| impetus | 8 of 8 | 0 | 0 | 0 |
| task queue | 4 of 8 | 8 | 4 | 4 |

See [`evaluation.md`](evaluation.md) for the per-scenario tables.

## Limits

- **One baseline.** The baseline is one reasonable task queue, not every possible
  one (see [the baseline](#the-baseline-a-persistent-task-queue)).
- **Scripted jobs.** Costs, durations and results are fixed, so these runs
  measure control decisions (what to start, wait for, defer, and stop), not
  planning quality or model behaviour.
- **One objective per scenario.** Interrupting one objective for a
  higher-priority one is covered by the arbiter's tests but not yet by an
  evaluation scenario.
- **Simulated crashes.** A crash closes the agent's store connection between
  steps. The finer-grained crash points, such as between commit and dispatch,
  are covered by `tests/integration/execution/test_crash_recovery.py`.

## The LLM-based evaluation

The simulated suite makes no model calls. `impetus eval --llm` puts real model
behaviour where it had scripts, at three depths (`src/impetus/eval/llm/`):

| Level | The model is | What is measured |
|---|---|---|
| 1. Interpreter (`interpretation.py`) | reading ten free-text messages (a colleague's note about a new explainer or a run's split; a customer asking for a feature or just saying thanks), each original, paraphrased, noisy, or misleading | Extraction precision and recall against gold labels. Decision agreement: whether the run ends exactly like a twin given the gold facts as data. Model calls and tokens, under two setups: the model alone, and rules, similarity, then the model. Each input is charged once, even across a restart. |
| 2. World (`world.py`) | deciding every job's result from a hidden description of what is true, as JSON with the fields the domain reads | The eight measures above for both systems, over repeated samples, plus malformed replies and contradictions (a run reporting two splits, a diagnosis with both a fix and a reproduction). Durations and costs stay scripted, and both systems face the same world in each sample. |
| 3. Planner (`planner.py`, `planner_runs.py`) | an agent doing each task with sandboxed tools backed by the scenario's ground truth, either on the task queue or with impetus choosing its work | Task success (the domain's checks, or a judge model where they cannot decide, as for a partial delivery), jobs, tool calls and extra calls, duplicates after restart, budget, time to deliver, model tokens, and wall time. |

Replies are recorded in cassettes (`eval/cassettes/`), one per model, keyed by
the exact prompt, with numbered samples for repeated runs. Replaying needs no
keys and makes no live calls; a reply that was never recorded stops the run
rather than skewing the results.

```
# Record (live calls, costs money; reads ASI_API_KEY from .env)
impetus eval --llm --record --env-file .env --model asicloud/minimax/minimax-m3 --repeat 3

# Replay (free, deterministic); several --model flags compare providers,
# and --judge holds the judge constant across them
impetus eval --llm --repeat 3 --model asicloud/minimax/minimax-m3 \
    --model gemini/gemini-3.8-flash --judge asicloud/minimax/minimax-m3 \
    --output docs/llm-evaluation.md

# The paper's figures, from the simulated suite and the runs file
# (no model calls; needs the plots extra: pip install 'impetus[plots]')
impetus eval --plots docs/report/figures
```

The report goes to `docs/llm-evaluation.md`, and every run to
`docs/llm-evaluation-runs.json`. Recording uses whatever providers are
configured (`asicloud`, `anthropic`, `gemini`, `minimax`, `openai_compatible`,
or a `module:factory`), and needs the provider's SDK extra installed.
