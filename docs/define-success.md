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

## Results

Recorded on the code at `7cdd02d`: Level 3 only, MiniMax M3 and Gemini 3.8
Flash, 3 samples, both systems, MiniMax M3 judging. 239 live calls, about
0.50M model tokens (323k MiniMax, 181k Gemini), within the declared 0.7M.
Replies are in `eval/cassettes/scoped-defined/`; the report, generated by
`impetus eval --llm --host scoped-defined --levels 3`, is
[`llm-evaluation-scoped-defined.md`](llm-evaluation-scoped-defined.md) and
replays identically with no live calls.

| | MiniMax, impetus | MiniMax, queue | Gemini, impetus | Gemini, queue |
|---|---|---|---|---|
| Runs succeeded, scoped host | 17 of 18 | 11 of 18 | 17 of 18 | 9 of 18 |
| **Runs succeeded, "succeeded" defined** | **17 of 18** | **11 of 18** | **18 of 18** | **9 of 18** |
| Tasks (scoped host) | 89 (104) | 96 (96) | 87 (98) | 96 (96) |
| Did its work, reported failure | 0 (20) | 0 (2) | 0 (13) | 0 (0) |
| Failed tasks | 0 (1) | 0 (0) | 0 (0) | 0 (0) |
| Tool calls made | 90 (139) | 93 (98) | 87 (99) | 96 (96) |
| Calls to another task's tool | 0 (1) | 0 (0) | 0 (0) | 0 (0) |
| Calls refused (allowance) | 16 (8) | 18 (7) | 0 (0) | 0 (0) |
| Malformed replies, all answered by a reprompt | 11 (7) | 9 (9) | 0 (0) | 0 (0) |

| Worked example, impetus, per run | MiniMax | Gemini |
|---|---|---|
| Scoped host | 21 tool calls (18 to 24), 25k tokens | 10 tool calls (9 to 11), 46k tokens |
| "Succeeded" defined | 7.3 tool calls (6 to 10), 11k tokens | 6 tool calls (6 to 6), 7.5k tokens |
| Runs succeeded | 3 of 3 | 3 of 3 |

**Against the predictions.** Every prediction held:

| Prediction | Result |
|---|---|
| Did its work, reported failure: at most 2 per model and system; 0 validate or recheck | Held: 0 everywhere |
| Failed tasks: at most 2 per model and system | Held: 0 everywhere |
| MiniMax: impetus 16 to 18, queue 9 to 12 | Held: 17 and 11 |
| Gemini: impetus 16 to 18, queue 9 | Held: 18 and 9 |
| Gemini's worked example under impetus: under 8 tool calls and 30k tokens per run, 3 of 3 | Held: 6 calls, 7.5k tokens, 3 of 3 |
| MiniMax's worked example under impetus: under 15 tool calls per run, 3 of 3 | Held: 7.3 calls, 3 of 3 |
| The queue fails every worked example and every run with two crashes, and with Gemini every reproduction ticket, by spending past the budget | Held: every one over budget. With MiniMax it also overspent in one reproduction ticket |
| Impetus succeeds in more runs than the queue with each model | Held: 17 against 11, 18 against 9 |

**Not predicted.** MiniMax's refused calls doubled, to 16 under impetus and
18 under the queue. All 34 were a second call to the task's own tool after a
first call had already run and used the task's allowance; none failed a task.
The one MiniMax impetus run lost (a reproduction ticket) was rejected by the
judge because the delivery claimed the inconclusive logs "confirm the problem
reproduces" while stating the reproduction itself was unaffordable: an
overclaim by the agent, not a judgement call about a correct partial delivery
as on the scoped host.

**What counts: holds.** With each model and system, no validate or recheck
task was reported as failed after its check; impetus's worked example used
far fewer tool calls than on the scoped host (7.3 against 21 with MiniMax, 6
against 10 with Gemini) and fewer tokens (11k against 25k, 7.5k against 46k);
and impetus succeeded in 17 and 18 runs, not fewer than on the scoped host.
The paper's Level 3 comparison holds as before: 17 against 11 with MiniMax,
18 against 9 with Gemini.

**What this says.** The remaining extra cost of impetus's worked example on
the scoped host came from the host's prompt, not from impetus: told what
"succeeded" means, the agent finishes a check that finds a problem as done,
and impetus does not retry it. Impetus's worked example now costs about as
many tool calls as the work needs (6 tasks), against the queue's 4, which
overspends. The scoped host's results stay as recorded and reported; the
host's default is not changed by this test.
