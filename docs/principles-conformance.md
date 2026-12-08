# MetaMo's principles in impetus: conformance report

Part 1 of the graded-selection work (design note: *Impetus - MetaMo and OpenPsi
Conformance and Variant*, iCog Management vault). It asks whether impetus, as
it stands, satisfies the five principles of MetaMo (Goertzel and Lian,
AGI-25). Nothing about impetus's behaviour was changed to answer it.

The checks are in `src/impetus/eval/principles.py`; the generated results are
in [`principles-results.md`](principles-results.md) (`impetus eval
--principles`), and the tests in `tests/integration/eval/test_principles.py`.

## Summary

Over 31 scenarios (the main suite and the four held-out workflows: ops H1–H5,
editorial G1–G5, casework C1–C5, research and support R1–S4), with impetus's
own goal selection, in simulation:

| Principle | Property checked | Result | Verdict |
|---|---|---|---|
| 1. Modular appraisal and decision | Deciding again with the proposals in reverse order gives the same decision | 564 of 564 decisions | **Holds** |
| 2. Reciprocal state simulation | The recorded snapshot is what the decision saw | 564 of 564 | **Holds**, with two caveats below |
| | A separately built arbiter replays the decision from its recorded snapshot | 564 of 564 | |
| 3. Parallel compositionality | Each objective delivers the same verdict run together as alone | 47 of 47 objectives, in 23 multi-objective scenarios | **Holds** for verdicts; 24 objectives deliver later together |
| 4. Homeostatic stability | No switch-back: no return to the interrupted goal while the interrupting goal is left unfinished | 0 switch-backs in 31 switches | **Holds** |
| 5. Incremental objective embodiment | No objective's priority changes across the snapshots its decisions saw | 0 changes | **Holds**, by construction |

Impetus satisfies all five principles as restated. The design note expected
principle 4 to be in doubt; it is not. The default's known weakness is a
different one, discussed under principle 4.

## How each principle was restated and checked

MetaMo states its principles about a motivational state $X = G \times M$ and
an update $F = D \circ \Psi$ (appraisal, then decision). Impetus has no such
state vector; its decisions are made by an arbiter on a recorded snapshot of
objectives and goals. Each principle is restated as a property of those
decisions.

The checks need each decision's inputs: its trigger, its snapshot, and the
proposals the motives made for it. The agent's loop records the snapshot but
not the proposals, so the evaluation wraps the agent's arbiter to capture every
call, and passes each call through unchanged. After each step, every committed
decision is matched to its call and checked.

### 1. Modular appraisal and decision

MetaMo: appraisal (how the agent feels) and decision (what it does) can be
swapped in order with only a small, controlled difference.

In impetus, appraisal (applying events, running interpreters, asking motives
for proposals) always happens before the decision in the same round, and the
arbiter writes nothing appraisal reads back: motives get a frozen snapshot, and
the commitment manager applies the decision afterwards. So the order of the two
cannot be swapped as MetaMo describes. The testable remainder is that the
decision must not depend on the order in which appraisal produced its results.

**Check**: decide again with the proposals reversed. **Result**: the same
decision in all 564 cases.

The check can fail: run with the FIFO policy instead of impetus, 9 of the main
suite's 85 decisions change when the proposals are reversed, because FIFO
breaks ties between work that arrived together by the order it was proposed in.
Impetus's ranking ends with a stable order by subject, so its decisions do not.

### 2. Reciprocal state simulation

MetaMo: another agent, given a map of this agent's state, can step into it and
continue exactly.

In impetus, the closest form is that another process can take over the
recorded state and continue: the decision trace records the snapshot each
decision was made on, and a restart continues from the store.

**Checks**: (a) the snapshot recorded in the store is, in content, the one the
decision saw; (b) an arbiter built separately from the same configuration,
given only what the store recorded (the trigger event, the snapshot at the
decision's time, and the proposals; `trace.replay`), makes the same decision
(action, rationale, objective, goal, and every alternative with its reason).
**Result**: both in all 564 cases.

The first version of this check found two gaps in the trace, both since fixed
(see *Follow-ups*):

1. **Recorded snapshots keep their first time.** Snapshots are stored by
   content, so an identical state recorded again keeps the time it was first
   recorded. Decisions depend on time (deadlines, slack), so a replay must use
   the decision's own time (`decided_at`), not the stored snapshot's.
   `trace.inputs` now re-times the snapshot (`trace.at_decision_time`), and
   `load_snapshot` says so.
2. **Proposals were not recorded.** The store alone could not replay a
   decision that adopted new work, because the proposals it chose among were
   not kept, and a decision's trigger could not be read back by its ID; the
   first version replayed with proposals captured during the run. Each
   decision now records its proposals, and the store reads events back by ID,
   so the check replays from the store alone.

### 3. Parallel compositionality

MetaMo: subsystems run in parallel and merged give nearly the same result as
merged and then run.

In impetus, several objectives share one arbiter and, where work is
foreground, one agent's attention. The property: each objective delivers what
it would deliver alone, except where they compete for the foreground.

**Check**: each multi-objective scenario is split into one scenario per
objective (its own configuration entry and its own inputs), and each
objective's verdict run alone is compared with its verdict run together.
**Result**: all 47 objectives in the 23 multi-objective scenarios get the same
verdict (delivered with checks passing, or partial with gaps stated) both ways.

Timing does change, as sharing the foreground implies: 24 of the 47 objectives
deliver later together than alone, by up to 3 hours (H2's incident, S1's and
S2's tickets), and none earlier. Every one of them still meets its deadline.

### 4. Homeostatic stability

MetaMo: small disturbances do not cause large swings; near the boundary of
acceptable states, the update damps change.

In impetus, the swing that matters is switching back and forth between pieces
of work. **Check**: a switch is a decision after which the previously active
goal is suspended; a switch-back is a return to the interrupted goal, within 3
decisions, while the goal that interrupted it is itself suspended unfinished.
Resuming after the interrupting goal finished, or blocked on its own job, is
normal and not counted. **Result**: 31 switches across the four held-out
workflows (none in the main suite), and no switch-back.

| Workflow | Scenarios | Switches | Switch-backs |
|---|---|---|---|
| ops (H) | 5 | 9 | 0 |
| editorial (G) | 5 | 8 | 0 |
| casework (C) | 5 | 6 | 0 |
| research and support (R, S) | 8 | 8 | 0 |
| main suite | 8 | 0 | 0 |

**What this means for Part 2.** The default does not oscillate. Its known
weakness, 7 unwarranted switches across the 23 held-out scenarios (reported
with the strict-switching and lookahead tests), is a different property:
**eagerness**. It interrupts work for a challenger with less slack whose
deadline is not threatened, and then finishes the challenger and returns; it
does not flip back and forth. MetaMo's stability principle is about
oscillation, so impetus satisfies it; what graded selection would have to
improve is how readily impetus interrupts, judged by the cost of interrupting,
which is the design document's own "cost of interruption" departure. Part 2's
motivation should be stated that way, not as fixing principle 4.

### 5. Incremental objective embodiment

MetaMo: the agent moves toward a new motivational target in small steps,
keeping a coherent self-model.

Impetus's form of this is stricter: an objective's priority is set by its
authority and never changed by the agent (the design note's principle 3). In
MetaMo terms, the goal weights do not drift at all.

**Check**: across every snapshot a decision saw, each objective's priority is
constant. **Result**: no change in any scenario. This holds by construction:
no input in these scenarios, and no code path in impetus, changes an
objective's priority after it is introduced. The test guards against one being
added.

## Limits of this check

- **Simulation only.** The LLM levels were not checked; their decisions use
  the same arbiter, so principles 1, 2, and 5 should carry over, but 3 and 4
  depend on the world and the agent.
- **Principles as restated.** MetaMo states its principles in category theory
  and analysis; these are impetus's operational versions. Principle 1 in
  particular is the narrow remainder (order of proposals), because impetus
  never decides before appraising.
- **The scenarios were written for impetus.** All 31 were built around its
  rules; the stress suite planned for Part 2 is meant to probe where they are
  weak.

## Follow-ups

1. ~~Record each decision's proposals with the decision, so any past decision
   can be replayed from the store alone.~~ Done: `Decision.proposals`
   (migration 0005), `GoalStore.event`, and `trace.replay`; principle 2 is now
   checked from the store alone.
2. ~~Document in the trace that replay must use `decided_at`, since stored
   snapshots keep their first time.~~ Done: `trace.at_decision_time`, used by
   `trace.inputs`, and noted on `load_snapshot`.
3. Restate Part 2's aim as reducing unwarranted (eager) switches without
   missing deadlines, not as fixing stability (in the pre-registration).
