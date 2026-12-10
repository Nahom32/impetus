# Timing pilot: smoke tests

The smoke tests declared in [`gaia2-timing-pilot.md`](gaia2-timing-pilot.md):
`wait_for_email` and `act_at_a_time`, systems A and B, MiniMax M3.1 Flash and
Gemini 3.8 Flash (Gemini judging), 1 run each. Three were run on 2026-12-10,
each after fixing what the one before found. As declared, they are reported
here and **not counted**; since deviation 3, these two scenarios are also left
out of the pilot's bar. Ledgers: [`gaia2-timing-smoke/`](gaia2-timing-smoke/)
(one line per run, as `impetus_are.pilot` writes them).

| | MiniMax A | MiniMax B | Gemini A | Gemini B |
|---|---|---|---|---|
| **1**: as pre-registered | | | | |
| `wait_for_email` | ✗ | ✗ | ✗ | ✗ |
| `act_at_a_time` | ✗ | ✗ | ✗ | ✗ |
| **2**: after deviations 1 and 2 | | | | |
| `wait_for_email` | ✓ | ✓ | ✓ | ✗ |
| `act_at_a_time` | ✓ | ✓ | ✓ | ✓ |
| **3**: after deviation 3 | | | | |
| `wait_for_email` | ✓ | ✓ | ✓ | ✓ |
| `act_at_a_time` | ✓ | ✓ | ✓ | ✗ |

No run, in any of the three, ended early (told the user it was done before the
last expected action was due).

## What each found

1. **Every run failed, for two faults, neither about timing.**
   - ARE's judge rejected every email in both systems: its checkers look for
     exactly `[[True]]`, Gemini writes `[[true]]`, and an unread answer is a
     rejection. In most runs the agent had done the right thing at the right
     time (for example, in `wait_for_email`, adding the lunch and replying 6–8 s
     after Kaia's email). Fixed by reading verdicts in any case
     ([deviation 1](gaia2-timing-pilot.md#deviations)).
   - impetus missed MiniMax's `**Yes.**` when asking whether Kaia's email was
     the awaited one, and held the agent for its one-hour limit (it acted at
     3,607 s). Fixed by reading the first word through markdown
     ([deviation 2](gaia2-timing-pilot.md#deviations)).
2. **7 of 8 passed.** Gemini with impetus failed `wait_for_email`: asked whether
   `New email received from kaianakamura@gaia2mail.com` *showed* that Kaia's email
   with the restaurant had arrived, Gemini said no, and impetus again held the
   agent for an hour. A weakness of the controller's design, fixed by asking
   whether the notification *could be* the awaited event and telling the agent
   to check; because this was designed after seeing the failure, the two smoke
   scenarios are left out of the bar
   ([deviation 3](gaia2-timing-pilot.md#deviations)).
3. **7 of 8 passed.** Gemini without impetus failed `act_at_a_time`: it sent the
   reminder on time (183 s, due at 180 s) but signed it "User", which ARE's
   signature check rejects by design. An agent error, not a wiring fault; nothing
   was changed for it.

## Tokens

| Smoke test | Tokens, all 8 runs | A, per run | B, per run |
|---|---|---|---|
| 1 | 839 k | 152 k | 58 k |
| 2 | 846 k | 167 k | 44 k |
| 3 | 797 k | 131 k | 68 k |

All model calls are counted, including the judge's and, for B, impetus's own.
Runs averaged about 100 k tokens, half the 200 k the budget assumed, so the
pilot's 160 runs should need about 20 M tokens, well inside the 80 M cap. In
all three, B used fewer tokens than A: with impetus holding it, the agent spends
no steps checking for the email or the time while it waits. The three smoke tests together cost
about 2.5 M tokens, under $0.50.

## Where this leaves the pilot

No wiring fault is known. The pilot is ready to run as declared, with the three
deviations, its bar judged on the six scenarios not used here.
