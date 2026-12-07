# Level 3: defining "succeeded" in the host's prompt

A pre-registered test. Committed **before** the host is changed and before
anything is recorded with the change; any later change is made in a separate
commit that says why.

## Question

On the scoped host (`docs/main-eval-scoped.md`), the agent often finishes a
task as not succeeded after doing it correctly. Replaying that recording with
the split failed-task measure (#48):

| Did its work, reported failure | MiniMax, impetus | MiniMax, queue | Gemini, impetus | Gemini, queue |
|---|---|---|---|---|
| Tasks | 20 | 2 | 13 | 0 |
| ... validate or recheck finding the splits inconsistent | 17 | 0 | 13 | 0 |
| ... log diagnosis returning "reproduce" | 3 | 1 | 0 | 0 |
| ... adding explainer D | 0 | 1 | 0 | 0 |

The domain does not treat these as failures: in the simulated cluster a
validate or recheck task succeeds once it has checked, whatever it finds, and
the reconcile task names the rerun; a diagnosis that cannot find the cause
returns `"reproduce": true` as its result. But the host's prompt says only
`"succeeded": true or false` and never says what it means, so the agent reads
it as "the results are good". The task then ends as failed, and impetus, as
it should for a failed task, tries it again. This is why, with Gemini,
impetus's worked example still uses 10 tool calls (9 to 11) and 46k model
tokens per run, against 4 calls and about 4k tokens for the queue.

This test asks: **if the prompt says what "succeeded" means, does the agent
stop reporting finished work as failed, and does impetus's worked example get
cheaper, without changing which runs succeed?**

## The change, opt-in

One `PlannerHost` option, `define_success`, off by default. It adds to the
host's system prompt:

> "succeeded" says whether you did the task, not whether what you found is
> good: a check that finds a problem has succeeded, and says what it found in
> summary and data. Set it to false only if you could not do the task.

Nothing else changes: the scoped host (`scoped` and `reprompt`), tools,
costs, turns, allowances, judge, and scenarios are as in
`docs/main-eval-scoped.md`. Both systems get the same host.

I considered the other fix, having the host treat a finish after the task's
own tool ran as done, and rejected it: it overrides the agent, and would pass
a task whose tool ran but whose work genuinely failed.

**Break condition**: with the option off, every existing report and replay
regenerates unchanged, including both scoped reports; otherwise the change is
wrong and is reverted.

## Procedure

1. Commit this document.
2. Add the option and `impetus eval --llm --host scoped-defined --levels 3`,
   which records to `eval/cassettes/scoped-defined/` and reports to
   `docs/llm-evaluation-scoped-defined.md`, in the scoped report's form. Tests
   make no live calls. Confirm the break condition.
3. Record the main evaluation's Level 3 only: MiniMax M3 and Gemini 3.8 Flash,
   3 samples, both systems, MiniMax M3 judging, as before. The changed system
   prompt means no earlier reply is reused. Expected cost under 0.7M live
   tokens (the scoped recording used 0.64M).
4. Report every result against the predictions, including misses. The earlier
   results stay as reported; the default host is not changed by this test.

## Predictions

| | MiniMax, impetus | MiniMax, queue | Gemini, impetus | Gemini, queue |
|---|---|---|---|---|
| Did its work, reported failure | at most 2 | at most 2 | at most 2 | at most 2 |
| ... validate or recheck | 0 | 0 | 0 | 0 |
| Failed tasks | at most 2 | at most 2 | at most 2 | at most 2 |
| Runs succeeded | 16 to 18 | 9 to 12 | 16 to 18 | 9 |

- **Impetus's worked example gets cheaper.** With Gemini: under 8 tool calls
  and under 30k model tokens per run (mean). With MiniMax: under 15 tool calls
  per run (mean), from 21. Still 3 of 3 with each model.
- **The queue keeps its structural failures**: with both models every run of
  the worked example and of three runs with two crashes, and with Gemini every
  reproduction ticket, by spending past the budget. The definition does not
  touch the mechanisms behind them.
- **Impetus keeps its advantage**: with each model it succeeds in more runs
  than the queue.

Not predicted to change: the judge rejecting a partial delivery of the
reproduction ticket, which lost one impetus run per model on the scoped host.

## What counts

The definition works if, with each model and system, no validate or recheck
task is reported as failed after doing its check, and impetus's worked
example costs fewer tool calls than on the scoped host, without impetus
succeeding in fewer runs (more than one fewer, with either model, than on the
scoped host: 17). If impetus loses runs, the report says which and why, and
the definition is not recommended as a default.

## Measures

As in `docs/main-eval-scoped.md`, with the agent table split as in #48.
