# The main evaluation's Level 3 on the scoped host

A pre-registered test. Committed **before** the research and support tools
are scoped and before anything is recorded; any later change is made in a
separate commit that says why.

## Question

The paper's headline Level 3 result (`docs/llm-evaluation.md`): with an LLM
agent doing the work, impetus succeeded in 16 of 18 runs with MiniMax M3 and
18 of 18 with Gemini 3.8 Flash, against 9 of 18 for the task queue with either
model. Those runs used the host as first run, which offers every tool in the
domain for every task. In the goal-selection experiment that host, not the
model, caused MiniMax's failures (`docs/level3-host.md`).

This test asks: **does the Level 3 comparison between impetus and the queue
hold when both run on the scoped host?** Both systems drive the same agent on
the same host, so the host may have hurt them unequally; the gap could shrink
or grow.

## Diagnosis, from the recorded runs

Replaying the recorded Level 3 runs and classifying every task with the
capability mapping below:

| | MiniMax, impetus | MiniMax, queue | Gemini, impetus | Gemini, queue |
|---|---|---|---|---|
| Runs succeeded | 16 of 18 | 9 of 18 | 18 of 18 | 9 of 18 |
| Tasks | 94 | 91 | 153 | 96 |
| ... failed | 15 | 10 | 74 | 0 |
| Tool calls made | 128 | 138 | 143 | 101 |
| ... to another task's tool | 36 | 48 | 0 | 5 |
| Calls refused (allowance) | 28 | 20 | 54 | 2 |
| ... to another task's tool | 25 | 18 | 54 | 2 |
| Malformed replies | 12 | 9 | 11 | 0 |

- **MiniMax** calls another task's tool in about a third of its calls under
  both systems, as in the goal-selection experiment.
- **Gemini under impetus**, in the worked example only: in the tasks that
  validate and reconcile results (capability `validate`), the agent tries to
  rerun explainer B itself, with `rerun_explainer`, another task's tool. The
  call is refused (it costs 3 GPU hours; the task is allowed 45 minutes), the
  task fails, and impetus tries again: all 74 failed tasks and 54 refused calls
  are these. This is why impetus used 20 to 33 tool calls and about 60k tokens
  per worked-example run against the queue's 5 or 6, the one case the paper
  reports impetus costing more. Impetus still delivered correctly, because
  the rerun did not fit the budget and its partial delivery said so.

## The change

The scoped host of `docs/level3-host.md` (`scoped` and `reprompt`), unchanged,
for both systems. The research and support tools declare the capabilities
they serve. A tool may serve several, so `Tool.capability` becomes
`Tool.capabilities` (a set); the ops tools keep the capability each already
declares.

| Pack | Tool | Serves |
|---|---|---|
| research | `run_explainer` | `run_explainer`, `extend_comparison` (adding a found explainer runs it) |
| research | `rerun_explainer` | `rerun_explainer` |
| research | `check_splits` | `validate` |
| research | `search_papers` | `paper_search` |
| support | `fetch_logs` | `request_logs` |
| support | `search_kb` | `kb_search` |
| support | `reply` | `reply_customer` |
| support | `analyze_logs` | `analyze_logs` |
| support | `reproduce` | `reproduce_issue` |
| support | `file_feature_request` | `file_feature_request` |

**Break condition**: with the options off, every existing report and replay
regenerates unchanged, including the scoped goal-selection replay; otherwise
the change is wrong and is reverted.

## Procedure

1. Commit this document.
2. Add the capabilities and `impetus eval --llm --host scoped --levels 3`,
   which records to `eval/cassettes/scoped/` and reports to
   `docs/llm-evaluation-scoped.md`, with how the agent did its tasks per model
   and system. Tests make no live calls. Confirm the break condition.
3. Record Level 3 only: both models, 3 samples, both systems, MiniMax M3
   judging, as before. Expected cost under 0.8M live tokens (the recorded
   Level 3 used about 0.4M per model).
4. Report every result against the predictions, including misses. The first
   run's results stay as reported; the paper reports both.

## Predictions

| | MiniMax, impetus | MiniMax, queue | Gemini, impetus | Gemini, queue |
|---|---|---|---|---|
| Calls (made or refused) to another task's tool | 0 | 0 | 0 | 0 |
| Failed tasks | under 10% | under 10% | under 10% | 0 to 5% |
| Runs succeeded | 16 to 18 | 9 to 12 | 18 | 9 |

- **The queue keeps its structural failures.** With both models it fails
  every run of the worked example (it runs the extra explainer and overspends),
  of three runs with two crashes (duplicates after restart overspend), and,
  with Gemini, of the ticket needing a reproduction (it runs the reproduction
  and overspends). These come from its execution mechanisms, not the agent.
  With MiniMax the queue now succeeds in 2 of 3 runs of each ticket. The two
  resolved tickets may rise to 3 of 3 once the agent does its tasks; the
  reproduction ticket may fall, because an agent that does the reproduction
  overspends, as Gemini's does. So the queue's range with MiniMax is 9
  (agreeing 3, resolved tickets 6, reproduction 0) to 12.
- **Gemini's worked example under impetus gets cheaper**: under 10 tool calls
  and under 30k model tokens per run, still succeeding in 3 of 3.
- **Impetus keeps its advantage**: with each model it succeeds in more runs
  than the queue.

## What counts

The paper's Level 3 conclusion holds on the scoped host if, with each model,
impetus succeeds in more runs than the queue, and the queue's failures remain
in the scenarios where its execution mechanisms fail. If the gap closes, the
report says so, and the paper reports it.

## Measures

As in `docs/llm-evaluation.md`: success, tool calls, extra tool calls,
duplicates, over budget, hours to deliver, model tokens. Added, per model and
system: tasks, failed tasks, tool calls, calls to another task's tool,
refused calls, malformed replies.

## Results

Recorded on the code at `8f2fff9`: Level 3 only, MiniMax M3 and Gemini 3.8
Flash, 3 samples, both systems, MiniMax M3 judging. 328 live calls, about
0.64M model tokens (367k MiniMax, 271k Gemini), within the declared 0.8M.
Replies are in `eval/cassettes/scoped/`; the report, generated by
`impetus eval --llm --host scoped --levels 3`, is
[`llm-evaluation-scoped.md`](llm-evaluation-scoped.md) and replays identically
with no live calls.

| Runs succeeded | MiniMax, impetus | MiniMax, queue | Gemini, impetus | Gemini, queue |
|---|---|---|---|---|
| Host as first run | 16 of 18 | 9 of 18 | 18 of 18 | 9 of 18 |
| **Scoped host** | **17 of 18** | **11 of 18** | **17 of 18** | **9 of 18** |

| Scoped host, per system | MiniMax, impetus | MiniMax, queue | Gemini, impetus | Gemini, queue |
|---|---|---|---|---|
| Tasks | 104 | 96 | 98 | 96 |
| ... failed | 21 | 2 | 13 | 0 |
| ... of them a check that correctly found the splits inconsistent | 18 | 0 | 13 | 0 |
| Tool calls made | 139 | 98 | 99 | 96 |
| Calls to another task's tool (made or refused) | 1, refused as not offered | 0 | 0 | 0 |
| Calls refused (allowance) | 8 | 7 | 0 | 0 |
| Malformed replies | 7 | 9 | 0 | 0 |

**Against the predictions.**

| Prediction | Result |
|---|---|
| No call to another task's tool, made or refused | **Missed** with MiniMax under impetus: one, in a worked-example validate task, to `run_explainer`; not offered, so answered "no such tool" at no cost. Held otherwise |
| Failed tasks under 10% (impetus, both models; queue with MiniMax), 0 to 5% (queue with Gemini) | **Missed** for impetus: 20% with MiniMax, 13% with Gemini. Held for the queue (2%, 0%). See below |
| MiniMax: impetus 16 to 18, queue 9 to 12 | Held: 17 and 11 |
| Gemini: impetus 18, queue 9 | **Missed** for impetus (17); held for the queue (9) |
| The queue fails every worked example and every run with two crashes, and with Gemini every reproduction ticket | Held: all by spending past the budget |
| Gemini's worked example under impetus: under 10 tool calls and 30k tokens, 3 of 3 | **Missed** on cost: 10 tool calls (9 to 11) and 46k tokens per run, down from 25 and 60k; held on success (3 of 3) |
| Impetus succeeds in more runs than the queue with each model | Held: 17 against 11, and 17 against 9 |

**The misses.**

- **Failed tasks.** In the worked example, explainer B ran on another split, so
  the tasks that validate and recheck the results find them inconsistent, and
  the agent correctly finishes them as not succeeded ("explainer B must be
  rerun on split-1"). The measure counts each as a failed task. These are 18
  of MiniMax's 21 and all 13 of Gemini's; the diagnosis's 74 for Gemini on
  the first host counted them the same way, so the prediction was mis-set.
  Without them, impetus's agent failed 3 of 104 tasks with MiniMax (three
  log diagnoses) and none of 98 with Gemini.
- **One reproduction-ticket run lost under impetus with each model.** Both
  were partial deliveries, which state that the 15-credit reproduction does
  not fit the budget, rejected by the judge (MiniMax M3): once because the
  findings named no root cause and no reply was sent, and once because, in
  the judge's view, analysing the logs (4 credits, the pack's own route) had
  wasted budget the reproduction needed. On the first host the same scenario
  lost one MiniMax run the same way. These are judgements of partial
  deliveries by one model, which the paper already lists as a limitation.
- **Gemini's worked example** got much cheaper (46k tokens and 10 calls per
  run, from 60k and 25) but not as cheap as predicted: each validate and
  recheck task still fails correctly, and impetus retries it.

**What counts: holds.** With each model, impetus succeeded in more runs than
the queue (17 against 11 with MiniMax, 17 against 9 with Gemini), and every
queue failure remains in a scenario where its execution mechanisms fail: it
spent past the budget in every worked example and every run with two crashes,
and with Gemini in every reproduction ticket. With MiniMax the queue gained two
runs (both resolved tickets, 3 of 3 each, as predicted possible); its
reproduction ticket stayed at 2 of 3. So the paper's Level 3 conclusion holds
on the scoped host, with a smaller gap for MiniMax (6 runs, from 7) and a
slightly smaller one for Gemini (8, from 9).

The first host's results stay as recorded and reported.

**Later: the failed-task measure.** The agent table now separates a task the
agent finished as not succeeded after running its own task's tool ("did its
work, reported failure") from a failed task, where it never ran that tool or
the host ended the task. Replaying the same recording, impetus has 20 such
tasks and 1 failed task with MiniMax (a recheck ended by the host), and 13
and 0 with Gemini; the queue has 2 and 0 with MiniMax. The figures above are
as first reported. That the agent reports failure at all where the domain's
scripted check reports success is the host's prompt leaving "succeeded"
undefined; it is not changed here.
