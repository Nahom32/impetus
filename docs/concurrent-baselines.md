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

## Results

Run on the code at `5832271`. Level 2 replays MiniMax M3 and Gemini 3.8 Flash,
3 samples, from `eval/cassettes/concurrent/`, seeded with the re-asked
world's recordings. Six replies were not recorded and were recorded live
(about 3k tokens, within the declared 20k): with each model, in each sample,
the corrective rerun of explainer B, which the concurrent queue starts and no
earlier system reached. Gemini was unavailable (503) on the first two
attempts; the third completed. The report, generated by
`impetus eval --concurrent-baselines`, is
[`concurrent-baselines-results.md`](concurrent-baselines-results.md) and
replays identically with no live calls.

| Valid | impetus | task queue | concurrent queue | FIFO, shared executor |
|---|---|---|---|---|
| Simulation (of 8) | 8 | 4 | 4 | 5 |
| Level 2, MiniMax (of 21) | 21 | 9 | 9 | 12 |
| Level 2, Gemini (of 21) | 21 | 9 | 9 | 12 |
| Over budget (simulation) | 0 | 4 | 4 | 0 |
| Duplicates after restart (simulation) | 0 | 4 | 9 | 0 |

| Hours to deliver, where all four are valid (simulation) | impetus | task queue | concurrent queue | FIFO, shared executor |
|---|---|---|---|---|
| single run | 1 h 30 | 1 h 30 | 1 h 30 | 1 h 30 |
| three runs, agreeing | 4 h 30 | 7 h 00 | **4 h 30** | 4 h 30 |
| ticket resolved | 4 h 15 | 4 h 40 | **4 h 15** | 4 h 15 |
| ticket resolved, crash | 4 h 15 | 5 h 50 | **5 h 25** | 4 h 15 |

Level 2 gives the same verdicts and hours as simulation with both models in
every sample.

**Against the predictions.**

| Prediction | Result |
|---|---|
| Every verdict in the scenario table (impetus 8, queue 4, concurrent queue 4, FIFO on the shared executor 5) | Held, scenario by scenario, in simulation and at Level 2 with both models |
| Concurrent queue and FIFO on the shared executor within 15 minutes of impetus wherever both are valid | Held for FIFO on the shared executor everywhere, and for the concurrent queue in three of four scenarios. **Missed** for the concurrent queue in the ticket with a crash: 5 h 25, 70 minutes behind |
| FIFO on the shared executor never over budget, never a duplicate; the concurrent queue over budget and duplicating wherever the sequential queue is | Held |
| Where FIFO on the shared executor fails, impetus delivers with the gap stated | Held: the worked examples and the reproduction ticket, each "delivered, checks fail" against impetus's partial delivery |

**The miss.** The agent is down from 1:00 to 1:10 in the ticket with a crash.
On restart the concurrent queue, being at-least-once, sends the request for
logs again and tracks only the new request, so it waits three more hours for
the logs: the diagnosis starts at 4:10 instead of 3:00. The 70 minutes are
the restart's, an execution mechanism, not a lack of concurrency; FIFO on the
shared executor, with exactly-once dispatch, is not delayed.

**Not predicted.** Starting everything at once makes the queue's
at-least-once restarts worse, not better: with more work in flight at each
crash, the concurrent queue duplicated 9 jobs in simulation against the
sequential queue's 4 (15 against 6 in three runs with two crashes at Level 2),
and made 14 unnecessary tool calls against 8. In the worked example it
delivered sooner than impetus (4 h 00) by running explainer D and the
corrective rerun alongside, over budget.

**What counts.**

- **Time: concurrency.** Wherever both are valid, the concurrent queue
  matches impetus's hours except after a crash, where the remaining gap is
  its at-least-once restart. FIFO on the shared executor matches impetus's
  hours in every scenario. The main evaluation's time gap is concurrency and,
  after a crash, exactly-once dispatch; none of it is goal selection.
- **Validity: execution mechanisms, then stopping.** Concurrency adds no
  valid delivery (4 of 8 either way). Admission, reservations, and
  exactly-once dispatch add one (the crash scenario) and remove every
  overrun and duplicate. The remaining three, the worked examples and the
  reproduction ticket, are impetus's stopping rule: where the work the
  objective needs does not fit the budget, impetus delivers what does with the
  gap stated, and FIFO delivers an incomplete result as if complete.
- In these single-objective scenarios, impetus's ranking and switching make
  no difference to time or validity; the goal-selection experiment, with
  competing objectives, is where they do.
