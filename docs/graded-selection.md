# Graded selection: does a continuous form beat impetus's discrete rules?

A pre-registered test (Part 2 of the graded-selection work; Part 1 is
[`principles-conformance.md`](principles-conformance.md)). Committed **before**
any code for it is written and before anything is run; any later change is
made in a separate commit that says why. Design note: *Impetus - MetaMo and
OpenPsi Conformance and Variant* (iCog Management vault).

## Question and aim

Impetus chooses what to work on with discrete rules: three deadline threat
levels, lexicographic ranking tiers, and a fixed switching rule per tier. On
the 23 held-out scenarios it never misses a deadline, but it makes 7
unwarranted switches: it interrupts work for a challenger with less slack whose
deadline is not threatened. Part 1 showed this is **eagerness, not
instability**: the default never switches back and forth (0 switch-backs in 31
switches), so it already satisfies MetaMo's stability principle.

**Aim**: make impetus interrupt less eagerly (fewer unwarranted switches)
without missing deadlines.

**Question**: does a **graded** (continuous, OpenPsi/MetaMo-like) form of
urgency and switching do this better than a **discrete** form given the same
information?

Two things could help, so the test separates them:

- **form**: continuous urgency and a continuous switching threshold, against
  discrete levels and step thresholds;
- **information**: how far the active step has got (progress) and how pressed
  the other objectives are (arousal), which the default does not use.

## The four cells

| | Current inputs (slack, threat, unlocks, cost) | Plus progress and arousal |
|---|---|---|
| **Discrete** | `AS_RUN_GUARDED` | `DISCRETE_INFORMED` |
| **Graded** | `GRADED_URGENCY` | `GRADED_FULL` |

Every cell keeps impetus's admission, budgets, stopping (honest partial
delivery), and executor; only ranking and switching differ. Every cell runs
without lookahead (as `AS_RUN`), so its deadline urgency is judged on the
candidate's next step. Every cell has the **deadline guard** (below), so the
cells differ only in form and information.

Reference points, reported but not part of the bar: impetus's default as it
is (`AS_RUN`, without the guard), strict switching, lookahead, and the switch
margin at zero.

### Shared definitions

For a candidate $c$ at decision time, from impetus's existing urgency estimate
(`arbiter/urgency.py`): $T(c)$ is the time to its objective's deadline, $W(c)$
the estimated duration of its next step, and
$\operatorname{slack}(c) = T(c) - W(c)$. For the active goal $g$,
$\operatorname{step}(g)$ is the estimated duration of its current step, counted
whole, as impetus's switch margin already counts it (`arbiter/switching.py`).

*Clarified after pre-registration, before any rule was written:* "estimated
remaining duration" above meant this. Shortening the step by its progress would
give the guard progress information, and the guard is in every cell, so the
current-inputs cells would no longer have only the current inputs; counting the
whole step keeps the cells differing only in form and information.

**Priority** is a strict first tier in every cell: work of a higher-priority
objective ranks first and interrupts.

**The deadline guard**, in every cell: if waiting for the active step would
leave the challenger no slack,
$$
\operatorname{slack}(c) - \operatorname{step}(g) < 0,
$$
switch. It uses estimates only (the agent does not know actual durations).

**Progress** of the active goal's current step:
$$
\pi = \min\!\left(1,\ \frac{t_{\text{now}} - t_{\text{start}}}{d_{\text{est}}(g)}\right),
$$
where $t_{\text{start}}$ is when its current attempt was dispatched and
$d_{\text{est}}(g)$ its estimated duration.

### `AS_RUN_GUARDED` (discrete, current inputs)

Impetus's default ranking (`RuleRanker`) and switching (`SwitchingPolicy`,
less slack alone interrupts), plus the guard.

### `DISCRETE_INFORMED` (discrete, plus progress and arousal)

`RuleRanker`, and a two-level switching threshold chosen from the same
information as `GRADED_FULL`:

- **High threshold**, when $\pi \ge 0.5$ and no candidate of another objective
  (other than the active goal's) is threatened (its threat is neither
  `THREATENED` nor `CRITICAL`): switch on the deadline tier only if the
  challenger's own deadline is threatened, as strict switching does.
- **Low threshold**, otherwise: less slack alone interrupts (the default's
  rule).

Priority and the guard as in every cell.

### `GRADED_URGENCY` (graded, current inputs)

Ranking by a continuous score within priority (the existing `ScoreRanker`
with a new `GradedScorer`); switching as `AS_RUN_GUARDED`.

$$
p(c) = \frac{W(c)}{T(c)}, \qquad
u(c) = \frac{1}{1 + e^{-k\,(p(c) - p_0)}}, \qquad
V(c) = w_u\, u(c) + w_l\, \operatorname{unlocks}(c) - w_c\, \operatorname{cost}(c),
$$

with $u(c) = 0$ for a candidate without a deadline, and
$\operatorname{cost}(c)$ its cost as a share of its objective's budget.

### `GRADED_FULL` (graded, plus progress and arousal)

Ranking as `GRADED_URGENCY`; switching by a continuous threshold:

$$
A = \max_{c' \notin \operatorname{obj}(g)} u(c'), \qquad
\theta = \operatorname{clip}\big(\theta_0 + \theta_p\,\pi - \theta_a\,A,\ \theta_{\min},\ \theta_{\max}\big),
$$

and switch from $g$ to the best challenger $c$ if priority or the guard says
so, or otherwise if
$$
V(c) - V(g) > \theta.
$$

### Declared parameters

Frozen here; any change is a new, declared variant.

| Parameter | Value | Used in |
|---|---|---|
| $k$ | 8 | graded urgency |
| $p_0$ | 0.8 | graded urgency |
| $w_u$ | 1.0 | $V$ |
| $w_l$ | 0.1 | $V$ |
| $w_c$ | 0.2 | $V$ |
| $\theta_0$ | 0.15 | `GRADED_FULL` |
| $\theta_p$ | 0.30 | `GRADED_FULL` |
| $\theta_a$ | 0.25 | `GRADED_FULL` |
| $\theta_{\min}$, $\theta_{\max}$ | 0, 0.5 | `GRADED_FULL` |
| progress level | 0.5 | `DISCRETE_INFORMED` |

## The stress suite

The 23 held-out scenarios are at a ceiling for this question (the default is
valid in all, durations are exact, and the scenarios were written around the
discrete rules), so the main test runs on a generated suite built to sit near
the rules' thresholds. A scenario is generated deterministically from its seed.

| Setting | Value |
|---|---|
| Domain pack | `editorial` for even seeds, `casework` for odd seeds (each scenario uses one pack) |
| Objectives | 3 to 6, uniformly |
| Kind of each objective | uniform over the pack's kinds (report, brief, answer; or filing, motion, letter) |
| Arrival | the first at 0:00; the others uniform in [0:00, 6:00], rounded to 5 minutes |
| Priority | 1 with probability 0.8, otherwise 2 |
| Deadline | arrival + the kind's total **estimated** duration × a factor uniform in [1.2, 4.0], rounded to 5 minutes |
| Budget | 2 × the kind's total estimated credits |
| Estimate errors | per outcome (e.g. "draft the brief"), the actual duration is the pack's estimate × $(1 \pm e)$, with $e$ uniform in [0.1, 0.5] and the sign uniform; the agent sees only the estimates |
| Resume cost | 15 minutes and 0.1 credits, as the editorial workflow |
| Primary seeds | 0 to 299 (300 scenarios) |
| Held-back seeds | 1000 to 1099 (100 scenarios), run only after the primary results are committed |

Outcomes with the same name share their error within a scenario (the script
sees outcome names, not objectives). Scenarios where some objective cannot
meet its deadline even alone, with actual durations, are kept and reported
separately; every policy faces them equally.

## Measures

Every policy runs on the same seeds, so every comparison is paired per seed.

**Primary**

- **Unwarranted switches.** A switch interrupts the active goal $g$
  (objective $X$) for a challenger of objective $Y$. It is warranted if $Y$ has
  higher priority than $X$, or if, with **actual** durations, finishing $g$'s
  current step first would have made $Y$ miss its deadline:
  $$
  t + r_{\text{actual}}(g) + R_{\text{actual}}(Y) > \operatorname{deadline}(Y),
  $$
  where $t$ is the switch time, $r_{\text{actual}}(g)$ the actual remaining
  time of $g$'s step, and $R_{\text{actual}}(Y)$ the actual duration of $Y$'s
  remaining steps. Otherwise it is unwarranted. The evaluation knows actual
  durations; the agent does not.
- **Missed deadlines**: objectives not delivered by their deadline (impetus
  expires an objective when its deadline passes, so a miss is an expiry, not a
  late delivery).

**Secondary**

- switches, and switch-backs (as in Part 1);
- warranted switches the policy did not make (it kept the active goal when a
  switch was warranted);
- valid runs, and credits spent;
- **time to spare**: for each delivered objective, its deadline minus its
  delivery time; reported as the mean and the minimum per scenario;
- **flow time**: for each delivered objective, delivery minus arrival; the
  mean per scenario;
- on the 23 held-out scenarios, each cell's valid runs and missed deadlines
  (regression).

Correction to the design note: it named "total lateness" as a measure, but a
missed deadline in impetus is an expiry, so there is no lateness to measure;
missed deadlines, time to spare, and flow time replace it.

**Statistics.** For each measure, totals and per-scenario means per cell, and
the paired difference between cells per seed with a 95% bootstrap confidence
interval (10,000 resamples of seeds, fixed resampling seed 0).

## The bar

**Graded wins** if, on the primary seeds:

1. `GRADED_FULL` makes at least 10% fewer unwarranted switches than
   `DISCRETE_INFORMED`, and the 95% interval of the paired difference
   excludes 0;
2. `GRADED_FULL` misses no more deadlines than `DISCRETE_INFORMED`;
3. on the 23 held-out scenarios, `GRADED_FULL` loses no valid run and misses no
   deadline that `AS_RUN` meets;

and (1) and (2) hold again on the held-back seeds.

The same comparison between `GRADED_URGENCY` and `AS_RUN_GUARDED` says whether
the form helps with the current inputs alone; between `DISCRETE_INFORMED` and
`AS_RUN_GUARDED`, whether the information helps in discrete form.

## Predictions

1. Both informed cells make fewer unwarranted switches than `AS_RUN_GUARDED`,
   by at least 20%, with no more missed deadlines: most of the default's
   eagerness is switching for a challenger that is not threatened, which both
   informed thresholds resist while the step is well under way.
2. **Graded does not beat discrete**: the difference between `GRADED_FULL` and
   `DISCRETE_INFORMED` in unwarranted switches is under 10% of
   `AS_RUN_GUARDED`'s count, and the bar above is not met. Information matters
   more than form.
3. `GRADED_URGENCY` and `AS_RUN_GUARDED` differ by under 10% in unwarranted
   switches: ranking by a continuous score changes which work comes first, but
   switching still follows the tiers.
4. Estimate errors cause missed deadlines in every cell, more where errors run
   long; the guard, which sees only estimates, does not prevent them.
5. On the 23 held-out scenarios, every guarded cell matches `AS_RUN`'s valid
   runs, and the informed cells make fewer of the 7 unwarranted switches.

These predictions are the authors' honest expectation; the test is designed so
that prediction 2 can fail.

## What counts

- **Graded wins** (the bar is met): confirm on the held-back seeds (part of the
  bar) and at LLM Level 2, then pre-register v2 (governor) and v3 (securing).
- **Information wins, form does not** (both informed cells beat
  `AS_RUN_GUARDED`, graded does not beat discrete): the simpler
  `DISCRETE_INFORMED` becomes the candidate for impetus's default, tested in a
  separate pre-registration; the graded form is not pursued further.
- **Neither helps**: reported as it is; nothing is adopted.

Whatever the result, impetus's default is not changed by this test.

## Break condition

With the new code present and unused, every existing report and replay
regenerates byte-identical (the simulation reports, the LLM evaluation and its
variants, the goal-selection reports, the concurrent baselines, and the
principles report). Otherwise the change is wrong and is reverted.

## Procedure

1. Commit this document.
2. Core additions, behaviour unchanged: `Urgency.left`; the active attempt's
   start time in the snapshot (from its dispatch request); `SwitchContext` and
   a `ContextualSwitching` protocol, which `RuleArbiter` calls when a switching
   rule supports it. Confirm the break condition.
3. `arbiter/graded.py` (`GradedParams`, the urgency curve, `GradedScorer`,
   `GradedSwitching`), the discrete informed switching, and the guard; the four
   cells in `eval/policies.py` (`GRADED_POLICIES`, not in `POLICIES`); unit
   tests for every formula (monotone urgency, $u = 0.5$ at $p = p_0$, $u = 0$
   without a deadline, $\theta$ within its bounds, rationales naming every
   value).
4. `eval/stress.py`, the seeded generator, with tests that a seed always
   produces the same scenario and that every setting is respected;
   `eval/graded.py`, the measures and report; `impetus eval --graded` writes
   `docs/graded-selection-results.md`. Confirm the break condition again.
5. Run on the primary seeds and the 23 held-out scenarios; commit the results
   and report them against every prediction, including misses.
6. Then run the held-back seeds and report them.

No model calls; no cost.
