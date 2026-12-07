# Level 2: re-asking a world that contradicts its facts

A pre-registered test. Committed **before** the world model is changed and
before anything is recorded with the change; any later change is made in a
separate commit that says why.

## Question

At Level 2 of the main evaluation (`docs/llm-evaluation.md`) a language model
plays the world: for each job, it says how the job turned out, from a hidden
description of what is true. After each run, `ModelWorld.contradictions()`
checks the replies against the facts, but only reports what it finds.

It finds the same contradiction in every run of the two worked-example
scenarios, with both models, in every sample and under both systems (24 of
24 runs). The facts say:

> Explainers A and C were evaluated on split-1; B was evaluated on split-2, so
> the results cannot be compared until B is rerun on split-1.

Asked for the job `run explainer B`, both models report
`"eval_split": "split-1"` ("Successfully ran explainer B on split-1"),
apparently doing the corrective rerun in place of the run. Their summaries of
the later validate and recheck jobs do mention split-2, but those jobs carry
no data the domain reads. So the domain sees three runs on split-1, never
reconciles or reruns anything, and the worked example plays out as "three
runs, agreeing": impetus delivers the full comparison in 5 tool calls (in
simulation it delivers the comparable subset, stating the rerun of B it
could not afford, in 6), and the queue still overspends. The paper reports
this as a world that "affected both systems equally"; in fact the worked
example's central event, the split mismatch, never happens at Level 2.

This test asks: **if the world is re-asked when a reply contradicts a fact
that can be checked, does Level 2's worked example contain the mismatch, and
do the systems then behave as in simulation?**

## The change, opt-in

One `ModelWorld` option, `reask`, off by default. After each reply, the
checks that `contradictions()` already makes on a single job are applied to
it:

- a run of an explainer whose true split is known reports another split;
- a rerun reports a split other than the one asked for;
- a diagnosis gives both a fix and a reproduction, or neither;
- a known-issue search gives an issue without its workaround, or the reverse.

If one fails, the world is asked again, with its reply and what it
contradicts appended to the prompt ("That reply contradicts the facts:
…; reply again."), at most twice. The last reply is used whatever it says,
so a world that will not agree stays counted as a contradiction. Every
re-ask is counted.

Nothing else changes: the facts, the world's system prompt, the scenarios,
the systems, the measures. Replies that pass the checks are used as before.

**Break condition**: with the option off, every existing report and replay
regenerates unchanged; otherwise the change is wrong and is reverted.

## Procedure

1. Commit this document.
2. Add the option and `impetus eval --llm --world checked --levels 2`, which
   records to `eval/cassettes/world-checked/` and reports to
   `docs/llm-evaluation-world-checked.md`, with re-asks counted. Tests make no
   live calls. Confirm the break condition.
3. Seed `eval/cassettes/world-checked/` with the main evaluation's recorded
   model replies, so that every prompt that has not changed is answered
   exactly as before, and only re-asks and the jobs that follow from them are
   new. Record Level 2 only: MiniMax M3 and Gemini 3.8 Flash, 3 samples, both
   systems. Then drop the replies this run did not use. Expected cost: under
   0.2M live tokens.
4. Report every result against the predictions, including misses. The first
   Level 2 results stay as reported; the default is not changed by this test.

## Predictions

| | MiniMax M3 | Gemini 3.8 Flash |
|---|---|---|
| Contradictions left after re-asking | 0 in every run | 0 in every run |
| Runs with a re-ask | only the worked-example scenarios | only the worked-example scenarios |
| Impetus in the worked examples (6 runs) | valid in 6: partial delivery stating the rerun of B, 6 tool calls, 4.5 hours, as in simulation | as MiniMax |
| Queue in the worked examples (6 runs) | valid in 0, over budget | as MiniMax |
| Valid runs in all (of 21) | impetus 21, queue 9 | impetus 21, queue 9 |

- Every scenario other than the two worked examples gives exactly the rows it
  gives now, because none of its prompts change.
- The worked example with a crash also matches simulation for impetus
  (partial delivery, 6 tool calls, no duplicates).

## What counts

The fix works if no contradiction remains with either model and impetus's
worked example at Level 2 now ends as in simulation, with the comparable
subset and the rerun of B stated. If impetus does not deliver validly once
the mismatch is real, the report says why, and the paper reports it.

## Measures

As for Level 2 in `docs/llm-evaluation.md`: validity, delivery, tool calls,
unnecessary calls, duplicates, over budget, hours to deliver, malformed
replies, contradictions. Added: re-asks per run.
