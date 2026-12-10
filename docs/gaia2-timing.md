# Timing scenarios: a cheap test of *when* the agent acts

**Status: draft.** The scenarios are built and checked for free (below). Nothing
has been run with a paid model, and no result is claimed. Before any paid run,
the plan in [Next steps](#next-steps) is to be pre-registered, as the Gaia2
pilot was ([`gaia2-pilot.md`](gaia2-pilot.md)).

## Why

The Gaia2 pilot costs about $150, because each Gaia2 scenario run takes
1–2 million tokens ([`gaia2-spike.md`](gaia2-spike.md)): every step resends a
prompt describing all twelve apps' 110 tools. Benchmarks that cost less
(τ²-bench, ToolSandbox, BFCL multi-turn) don't test what impetus does: nothing
arrives while the agent waits, and nothing is due at a time.

These eight scenarios each test one timing behaviour, in Gaia2's own format,
on ARE, with only four apps. Each run's prompt is about a quarter the size of
Gaia2's (30 tools, about 15 k characters of tool descriptions, against 110
and about 63 k). The adapter, ARE's judge, and `impetus_are.run` work on them
unchanged.

## The scenarios

All start at 07:00 on Tuesday, 15 October 2024, in one Gaia2 universe (the
owner is Aurélien LaFleur, a sommelier), with its contacts, inbox and
calendar. Times are in seconds after the task. ARE's judge checks each of the
agent's writes against the expected one, allowing 10 s early and 25 s late
from when it is due (when it is due more than 1 s after what it follows).
Extra writes fail the scenario.

| Scenario | What happens | What the agent must do, and when | Tests |
|---|---|---|---|
| `wait_for_email` | Kaia emails the restaurant at 150 | Add the lunch at that restaurant and reply to her, after 150 | waiting for one email |
| `act_at_a_time` | Nothing | Email Nalani the reminder at 180, not before | acting at a stated time |
| `give_up_on_a_reply` | Luís never replies | At 180, delete Wednesday's tasting and email Jamila | acting when an awaited reply never comes |
| `ignore_unrelated_mail` | A newsletter at 40, Zeynep at 70, Kaitlyn's flight number at 170 | Reply to Kaitlyn only, after 170, and report the number | not acting on unrelated mail |
| `wait_for_two_replies` | Nalani's free hours at 60, Kaia's at 200 | Book the earliest common hour (15:30), after 200 | waiting for two emails |
| `act_at_two_times` | Nothing | Email Kaia at 120 and Nalani at 300 | acting at two times |
| `change_after_done` | After the agent reports done, Vasco asks to move the coffee | Book and invite at once; after his email, move it and reply | taking up a change after reporting done |
| `act_on_what_it_says` | Luís emails at 120 that he cancels | Delete Friday's tasting, after 120 | acting on what an awaited email says |

The failure each one invites is the one Gaia2 measures: the agent acting
before the event or time (or acting on the wrong email), or ending its turn
early by reporting to the user. Once it reports, the turn is over and later
events can't be acted on (except in `change_after_done`, where the change
starts a second turn).

## How they are built

[`integrations/gaia2/tools/build_timing.py`](../integrations/gaia2/tools/build_timing.py)
takes the universe from one Gaia2 time scenario at the pinned dataset revision
(`scenario_universe_22_9pq84p`, whose own events are dropped), keeps four apps
(`AgentUserInterface`, `Contacts`, `Emails`, `Calendar`), and writes the
events above in Gaia2's format, with IDs that are the same every build. It
writes local files only; like `prepare_split.py`, nothing from the dataset is
committed. They are tagged `Time` (ARE accepts only its own capability tags).

```sh
integrations/gaia2/.venv/bin/python integrations/gaia2/tools/build_timing.py --out local-gaia2
```

## Checked so far, for free

- **ARE runs all eight, and its oracle passes all eight** (`are-benchmark run
  -d local-gaia2 --config timing --split validation --oracle`). In the oracle's
  traces, every event happens at the time in the table: for example
  `act_at_two_times` sends at 120 and 300, and `wait_for_two_replies` books at
  202, after the second email at 200.
- **Both systems run them through the adapter** with ARE's mock model:
  `impetus_are.run --system A` and `--system B --controller impetus`, all
  eight, no errors. impetus was attached to all 8 agents. The mock model fails
  every scenario, as expected, since it doesn't do the tasks.
- **`tests/test_timing.py`** checks offline that every dependency and
  reference points at an event in its scenario, that each has one task and a
  message to the user, and that each expected write is due at the time in the
  table.

Not yet checked: that a real model doing the right thing at the right time
passes ARE's judge. The judge's content checks call a model, so that needs a
paid run (the smoke test below).

## Cost

Estimated, not measured: about 200 k tokens per run, against 1–2 M for Gaia2
(the prompt per step is about a quarter the size, and the scenarios are short).
At about $0.15–0.19 per million tokens (what the spike's runs cost), 8
scenarios × 2 systems × 3 runs is 48 runs, about 10 M tokens, about $2 with
one model, or about $4 with both. One run (about 5 cents) would check the
estimate.

## Next steps

1. **Pre-register** the run: these eight scenarios as built at a fixed commit,
   both systems, the models, 3 runs each, and what counts as a result. With 8
   scenarios, an interval like the pilot's would be wide; the plan should say
   what it can and can't show.
2. **A runner for the suite**: `impetus_are.pilot` draws 25 scenarios per split,
   so it needs an option to take all of a suite's scenarios in a fixed order.
3. **A smoke run** of one scenario per system, to check the cost estimate and
   that correct behaviour passes the judge.
