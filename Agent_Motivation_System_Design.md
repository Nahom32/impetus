# Impetus — a motivation system for software agents

## Purpose

A tool-using agent needs to decide what deserves attention between tool calls and across sessions. Impetus decides which goal to start, continue, suspend, or close. The host planner chooses how to achieve the selected goal. The first version assumes one foreground goal and multiple outstanding tool jobs.

Consider a research agent asked to compare three temporal graph explainers under a fixed compute budget. A scheduler can wake it when a run finishes. The motivation layer also needs to recognize when a result undermines the comparison, decide whether a correction deserves compute, and know when there is enough evidence to deliver.

## Architecture

```mermaid
flowchart TD
    E[Event adapter] -->|Update state| G[Goal store]
    G -->|Event and snapshot| M[Motive plugins]
    M -->|Propose goals| A[Arbiter]
    G -->|Current commitments| A
    S[Function and instruction skills] -->|Register| R[Capability registry]
    R -->|Available skills and costs| A
    A -->|Decision| C[Commitment manager]
    C -->|Persist transitions| G
    C -->|Dispatch selected goal| X[Execution adapter]
    X --> H[Host planner and executor]
    R -->|Skill definitions| H
    H -->|Progress and outcomes| E
```

| Module | Owns | Produces |
|---|---|---|
| Event adapter | Normalization of user requests, observations, callbacks, timers, and cancellations | Typed events with stable IDs and provenance |
| Goal store | Objectives, goals, dependencies, checkpoints, budgets, and evidence | A consistent snapshot for each decision |
| Motive plugins | Domain-specific reasons to pursue an outcome | Candidate goals with supporting evidence |
| Capability registry | Available tools and workflows, permissions, preconditions, and cost estimates | Feasibility information for candidates |
| Arbiter | Comparison of starting, continuing, waiting, and delivering | A decision and its rationale |
| Commitment manager | Goal transitions, reservations, wake conditions, and dispatch | Durable execution requests |
| Execution adapter | Communication with the host planner or tool runtime | Progress, failures, artifacts, and actual costs |

A capability plugin gives the agent a way to act. A motive plugin gives it a reason to act. Installing a paper-search provider exposes search to the planner. An evidence-checking motive can propose a search when two sources disagree on a claim central to the requested report.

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
