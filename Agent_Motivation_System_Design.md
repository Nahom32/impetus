# Impetus — a motivation system for software agents

## Purpose

A tool-using agent needs to decide what deserves attention between tool calls and across sessions. Impetus decides which goal to start, continue, suspend, or close. The host planner chooses how to achieve the selected goal. The first version assumes one foreground goal and multiple outstanding tool jobs.

Consider a research agent asked to compare three temporal graph explainers under a fixed compute budget. A scheduler can wake it when a run finishes. The motivation layer also needs to recognize when a result undermines the comparison, decide whether a correction deserves compute, and know when there is enough evidence to deliver.

## Architecture

```mermaid
flowchart TD
    I[Inputs: requests, observations, callbacks, timers, cancellations] --> E[Event adapter]
    E -->|Apply once| G[Goal store]
    G -->|Applied event| N[Interpreters]
    N -->|Observation| E
    G -->|Event and snapshot| M[Motive plugins]
    M -->|Propose goals| A[Arbiter]
    G -->|Current commitments| A
    S[Function and instruction skills] -->|Register| R[Capability registry]
    P[Domain pack] -->|Skills| R
    P -->|Motives| M
    P -->|Completion and delivery checks| C
    R -->|Available skills and costs| A
    A -->|Decision| C[Commitment manager]
    A -->|Decision and snapshot| T[Decision trace]
    C -->|Persist transitions and dispatch requests| G
    G -->|Pending dispatch requests| D[Dispatcher]
    D -->|Dispatch selected goal| X[Execution adapter]
    X --> H[Host planner and executor]
    R -->|Skill definitions| H
    H -->|Progress and outcomes| E
```

| Module | Owns | Produces |
|---|---|---|
| Event adapter | Normalization of user requests, observations, callbacks, timers, and cancellations | Typed events with stable IDs and provenance, applied exactly once |
| Goal store | Objectives, goals, dependencies, checkpoints, budgets, evidence, decisions, and pending dispatch requests | A consistent snapshot for each decision |
| Interpreters | Reading free text in applied events, from pattern rules through embedding similarity to a language model | Interpretations recorded as observation events, reused on replay |
| Motive plugins | Domain-specific reasons to pursue an outcome | Candidate goals with supporting evidence |
| Capability registry | Available tools and workflows, permissions, preconditions, and cost estimates | Feasibility information for candidates |
| Arbiter | Comparison of starting, continuing, waiting, and delivering | A decision and its rationale |
| Commitment manager | Goal transitions, reservations, wake conditions, and dispatch requests | Durable execution requests |
| Execution adapter | Communication with the host planner or tool runtime, and reconciliation after a restart | Progress, failures, artifacts, and actual costs |
| Decision trace | The snapshot and budgets behind each decision | A record of each decision a person can read |
| Domain pack | One kind of work: its skills, motives, and completion and delivery checks | The domain-specific parts, loaded by configuration |
| Runtime | Wiring the other modules together, the main loop, timers, configuration, and the CLI and HTTP server | A running agent |

A capability plugin gives the agent a way to act. A motive plugin gives it a reason to act. Installing a paper-search provider exposes search to the planner. An evidence-checking motive can propose a search when two sources disagree on a claim central to the requested report.

The modules depend only on a shared core of records and protocols, never on each other, and only the runtime wires them together. Domain packs build on the core and never on another module's internals, and nothing depends on a pack. These rules are checked by import-linter contracts in `pyproject.toml`. External adapters (harnesses, executors, model providers, embedders, and packs) import only from `impetus.plugin`, a versioned surface (`docs/plugins.md`). `docs/glossary.md` describes each module.

## Plugin contracts

A motive implements `propose(event, snapshot) -> proposals`. It receives a read-only snapshot. A planner adapter implements `dispatch(goal, allowance, attempt_id)` and returns outcomes through events. The core owns adoption, deduplication, and budget allocation.

| Record | Required information |
|---|---|
| Objective | User or policy that authorized it, scope, desired outcome, priority, budget, optional deadline |
| Proposal | Parent objective, stable deduplication key, target outcome, triggering evidence, success check, expected benefit, required capability, estimated cost |
| Adopted goal | ID, lifecycle state, dependencies, reserved allowance, checkpoint, wake condition, outstanding jobs |
| Decision | Trigger, alternatives, reasons for selection or exclusion, budget at decision time |
| Outcome event | Unique event ID, goal and attempt IDs, external job ID if available, evidence, status, actual usage |

A knowledge graph can supply evidence that a single goal unblocks several deliverables. An LLM can interpret ambiguous evidence or suggest a goal. Both use the same interfaces as simpler implementations.

## Decision policy

1. Apply each incoming event once. Update evidence and actual usage, then wake goals whose dependencies have changed.
2. Ask subscribed motives for proposals. Merge proposals with the same objective and outcome while retaining their evidence.
3. Check scope, permissions, prerequisites, and remaining budget. Reserve enough capacity for outstanding jobs before admitting new work.
4. Rank eligible work by user priority, then time-critical threats to completion, then the required deliverables it unlocks. Use estimated cost to break ties. Retain the active goal when the expected advantage of switching is smaller than the cost of interruption.
5. Record the decision and dispatch, wait, or deliver. Reconsider on a relevant observation, a deadline, a failure, or a user instruction.

A useful urgency estimate names a consequence. If validation takes 45 minutes and the report is due in an hour, delaying it by 20 minutes jeopardizes delivery. The decision trace should preserve that reasoning.

## Goal lifecycle

| Transition | Condition |
|---|---|
| Candidate → Ready | The core admits the proposal and prerequisites are available. |
| Ready → Active | The arbiter selects the goal and its allowance is reserved. |
| Active → Suspended → Ready | More valuable work warrants interruption. Save a checkpoint and a resumption condition. |
| Active → Blocked → Ready | Progress requires an external event. Record the job or dependency that can wake it. |
| Active → Satisfied | Observable evidence passes the completion check. |
| Any open state → Closed | Record cancellation, expiry, unrecoverable failure, or partial delivery as the closure reason. |

**Stopping rule.** Deliver when the objective's checks pass. Wait when an outstanding job can still enable progress. If every remaining path exceeds the budget, deliver the useful partial result and identify the unresolved condition. A late callback for a closed goal can settle costs without reopening it.

## Worked example

| Event | Decision |
|---|---|
| Two explainer runs finish and a third is queued. | Validate existing results while waiting. Register the queued job as a wake condition. |
| The results use incompatible evaluation splits. | Propose a correction under the original comparison objective. Attach the conflicting split identifiers. |
| A search uncovers a fourth explainer. | Defer it. Adding a model consumes budget while leaving the requested comparison unresolved. |
| The third run completes. | Recheck the comparison using the available artifacts. |
| A corrective rerun exceeds the allowance. | Deliver the comparable subset, identify the excluded result, and estimate the cost of resolving it. |

## Implementation and evaluation

Start with a single process, SQLite, an explicit arbitration policy, and a simulated executor. Implement two motives first: resolving a blocker and checking evidence that could change the deliverable. Commit state changes and pending dispatch requests in the same transaction. After restart, reconcile attempt IDs with executor job records before retrying. Keep a running job's reservation until its final usage is known.

Compare against the same planner with a persistent task queue. Hold tools, model, budget, and completion criteria constant. Measure valid deliveries, unnecessary tool calls, resource use, time to resume, and duplicate executions after restart. Include straightforward tasks to expose overhead.

Repeat the test in a second domain, such as a support agent waiting for diagnostic logs. Reuse the arbiter, lifecycle, persistence, and accounting. Replace domain motives, capabilities, and completion checks. The first milestone is an agent that can interrupt useful work for a better reason, resume it at the right event, and stop within budget in both settings.

## Implementation status

This section records where the implementation has gone beyond this design or
departs from it. The design above is updated where the code adds to it; the
departures below are listed rather than written into the design, because
they are places the code does less than the design asks.

### Added to the design

- **Interpreters.** Free text in events is read by layered interpreters:
  pattern rules first, then embedding similarity, then a language model, each
  consulted only when the cheaper one is not sure. What they find is recorded
  as an observation event, so a replay or a restart does not call the model
  again. A model's goal suggestions become ordinary proposals through a
  built-in motive, so the core still admits them and charges them to a budget.
  Proposals that say the same thing in different words are merged by
  embedding similarity, as well as by exact outcome.
- **Exactly-once dispatch.** The commitment manager writes each dispatch
  request in the same transaction as the decision behind it, and a separate
  dispatcher sends it. Before sending, the dispatcher asks the executor
  whether it already holds a job for that attempt, so a crash between the two
  never runs an attempt twice.
- **Decision trace.** Every decision records the snapshot it was made from and
  each objective's budget, and can be rendered as text listing every
  alternative and why it was chosen, ranked lower, or excluded.
- **Domain packs.** A domain's skills, motives, completion checks, and delivery
  check are one pack, loaded by configuration. The packs are research and
  support (the two settings of the first milestone), and ops, editorial, and
  casework, which were written as held-out workflows for the evaluation.
- **Foreground work.** A skill can be marked as foreground: the agent's own
  work, which holds its attention, and is paused (its attempt stopped) when
  the agent switches away. Other skills are external jobs that run alongside.
  This makes "one foreground goal and multiple outstanding tool jobs"
  concrete. Two lifecycle transitions follow from it: Ready → Blocked, for an
  external job started alongside foreground work, and Ready → Satisfied, for a
  goal whose job finished with a result that already passes its check.
- **Replaceable goal selection.** Ranking, switching, and stopping form one
  `Selection`, which the evaluation replaces with a first-in-first-out queue
  or a preemptive deadline scheduler while everything else stays the same.
  Impetus's own selection has options that are off by default: lookahead on
  an objective's remaining work, strict switching, and a configurable switch
  margin (`switch_margin_minutes`).
- **Running an agent.** A TOML configuration, an `impetus` CLI that runs
  inputs or evaluations, an HTTP server for harnesses that push events, a
  model-backed host, and a contract test suite that host adapters run against
  their own code.

### Departures from the design

1. **The cost of interruption is a rule, not an estimate.** The decision
   policy keeps the active goal "when the expected advantage of switching is
   smaller than the cost of interruption". The implementation estimates
   neither. The ranking tier that separates the challenger from the active
   goal decides: higher priority or less slack interrupts, more unlocked
   deliverables interrupts only above a margin, and lower cost never does.
   Less slack alone can therefore interrupt work that could have finished
   first without missing the deadline. The switch margin and strict switching
   are opt-in approximations of the comparison; neither is the default
   (`docs/strict-switching-results.md`, `docs/lookahead-third-results.md`).
2. **Expected benefit is not used.** Proposals carry it, and merging keeps it
   as text, but nothing ranks or decides on it.
3. **A newly found explainer is deferred by permission, not by budget.** In
   the worked example, the fourth explainer is deferred because adding a model
   "consumes budget while leaving the requested comparison unresolved". The
   research pack defers it because adding an explainer to the comparison needs
   the user's approval, which the agent is not granted, so admission excludes
   it. The decision is the same; the reason recorded is the missing
   permission.
4. **No knowledge graph.** Ranking accepts a `Scorer` for valuing work, such
   as a knowledge graph counting the deliverables a goal unblocks, but none is
   implemented. The number of deliverables a goal unlocks comes from its
   proposal.

### Evaluation

The comparison with a persistent task queue, the second domain, and the
first milestone are reported in `docs/evaluation.md`, `docs/llm-evaluation.md`,
and `docs/report/impetus-report.tex`.
