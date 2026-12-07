# Concurrent baselines for the main evaluation

A pre-registered test. Committed **before** the baselines are built and before
anything is run with them; any later change is made in a separate commit that
says why.

## Question

The main evaluation (`docs/evaluation.md`, `docs/llm-evaluation.md`) compares
impetus with a persistent task queue that runs **one task at a time** and
waits for each job to finish. Impetus starts independent jobs together. So
part of impetus's advantage in hours to deliver (in simulation, 4 h 30 min
against 7 h 00 min for three agreeing runs) comes from concurrency, not from
goal selection; the paper says so in its limitations and lists a concurrent
queue as future work.

This test asks: **how much of each gap between impetus and the queue is
concurrency, how much is impetus's execution mechanisms (admission,
reservations, exactly-once dispatch), and how much is goal selection itself?**

## The baselines

Two systems are added to the main evaluation's scenarios. Neither changes
impetus or the existing queue.

| System | What it is | Differs from impetus in |
|---|---|---|
| task queue (as before) | One task at a time, no admission, no reservations, at-least-once after a crash, delivers when drained | concurrency, execution mechanisms, goal selection |
| **concurrent queue** | The same queue, but it starts every queued task as soon as it is queued, while spending is under the limit. Everything else unchanged | execution mechanisms, goal selection |
| **FIFO, shared executor** | Impetus's execution (admission, reservations, concurrency, exactly-once dispatch and reconciliation) with the FIFO policy of the goal-selection experiment: arrival order, never interrupt, deliver when drained, no partial delivery | goal selection |

So moving down the table adds one group of mechanisms at a time: the queue →
concurrency → execution mechanisms → impetus's goal selection.

The concurrent queue has no limit on how many tasks run at once: each
scenario has at most a handful, and a limit would only reintroduce waiting.

**Break condition**: every existing report and replay regenerates unchanged;
otherwise the change is wrong and is reverted.

## Procedure

1. Commit this document.
2. Add the concurrent queue (an option of `QueueBaseline`) and
   `impetus eval --concurrent-baselines`, which runs the eight main scenarios
   with all four systems in simulation and at Level 2, replaying the re-asked
   world's recordings (`eval/cassettes/world-checked/`, MiniMax M3 and Gemini
   3.8 Flash, 3 samples), and reports to `docs/concurrent-baselines-results.md`.
   Tests make no live calls. Confirm the break condition.
3. If a Level 2 job the new systems run was never recorded, record it
   (`--record`), expected under 20k live tokens; report how many.
4. Report every result against the predictions, including misses.

Level 3 is not part of this test: the agent's prompts depend on what each
system dispatches and when, so it would need a new recording of every run.

## Predictions

Simulation (8 scenarios); Level 2 is predicted to give the same verdicts with
both models in every sample, because the re-asked world follows its facts.

| Scenario | impetus | task queue | concurrent queue | FIFO, shared executor |
|---|---|---|---|---|
| single run | valid | valid | valid | valid |
| three runs, agreeing | valid | valid | valid | valid |
| worked example | valid (partial, gaps stated) | over budget | **over budget** (runs explainer D and the corrective rerun) | **delivered, checks fail** (D and the rerun are not admitted; no partial delivery) |
| three runs, two crashes | valid | over budget, duplicates | **over budget, duplicates** (every running job is started again after each crash) | **valid**, no duplicates |
| worked example, crash | valid (partial) | over budget, duplicates | **over budget, duplicates** | **delivered, checks fail** |
| ticket resolved | valid | valid | valid | valid |
| ticket resolved, crash | valid | valid, 1 duplicate | **valid, 1 duplicate** | **valid**, no duplicates |
| ticket needing a reproduction | valid (partial) | over budget | **over budget** (runs the reproduction) | **delivered, checks fail** (the reproduction is not admitted) |
| **Valid** | **8** | **4** | **4** | **5** |

- **Hours to deliver.** In every scenario where both deliver validly, the
  concurrent queue and FIFO on the shared executor deliver within 15 minutes
  of impetus (in simulation: single run 1 h 30, three agreeing runs 4 h 30,
  ticket resolved 4 h 15, ticket with a crash 4 h 15). The time gap in the
  main evaluation is therefore concurrency.
- **Over budget and duplicates.** FIFO on the shared executor never goes over
  budget and never duplicates a job; the concurrent queue does wherever the
  sequential queue does.
- **Where FIFO on the shared executor fails,** impetus delivers the
  comparable subset or the diagnosis with the gap stated: the remaining
  validity gap is goal selection's stopping rule (honest partial delivery),
  not execution.

## What counts

The time gap is attributed to concurrency if the concurrent queue matches
impetus's hours (within 15 minutes) wherever both are valid. The validity gap
is attributed to execution mechanisms if the concurrent queue is still valid
in no more scenarios than the sequential queue, and to goal selection if FIFO
on the shared executor fails exactly where a partial delivery is needed.
Results that do not fit are reported as they are.

## Measures

As in the main evaluation: validity and delivery, tool calls, unnecessary
calls, resources against the budget, duplicates after a restart, and hours to
deliver.
