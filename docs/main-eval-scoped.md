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
