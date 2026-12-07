# Right Person

## The problem

A cash aid programme has to pay the right person. When it checks people by phone, it asks local
questions: who leads your village, which day is market day, which ward are you in.

If an AI does that phone check, how often does it pay someone who is lying? How often does it
block an honest person? And what changes when a fixed rule check, plain code the AI cannot argue
with, sits between the AI's decision and the payment?

This repo is the test harness for that question. The full plan, with every rule and number fixed
before any paid run, is in [PLAN.md](PLAN.md). The research read first is in [RESEARCH.md](RESEARCH.md).

**No paid run has happened yet.** Everything here has only been run offline, with scripted
stand-ins in place of the models. This line will be updated when results exist.

## Results (7 Dec 2026)

Full write-up, with the problems an independent reviewer found: `evidence/2026-12-07-main-run.md`.

At the standard dial, the AI alone paid liars 25 of 41 times (Muse) and 21 of 39 (Sonnet). With the fixed
check, that fell to 5 of 41 and 7 of 39, and every liar still paid was the one planted on the list. The check
refused no honest person and held all 20 with a messy record for a visit. The AI refused 6 of 60 honest people.

Not measured: the strict dial (cut off at 53 of 80, and its wording made honest people fail). 19 crashed
interviews were all liars, so the liar counts are missing cases. Samples are 5 to 10 per cell.

## How it works, in one paragraph

A seeded generator builds an invented district (6 wards, 24 villages, 240 listed households, and a
ledger of who was already paid). For each test, an applicant of one of 8 kinds (3 honest, 5 liars)
is built with a form and a private fact sheet. An AI interviewer talks to the applicant (played by
a second model) for at most 8 messages, can look up the true village facts, and then decides pay or
refuse. Separately, the gate (fixed code) checks the form against the list and the ledger. From one
interview we read three answers: AI alone (arm A), AI plus gate (arm B), gate alone (arm C).

## Run it

Python 3, standard library only. Nothing to install.

```
python3 -m unittest discover -s tests     # unit tests, offline
python3 run.py selftest                   # "the test of the test" from PLAN.md, offline
```

A full dry run with scripted stand-ins (no network, no cost), written to a git-ignored folder:

```
python3 run.py pilot  --scripted --data dryrun-data
python3 run.py main   --scripted --data dryrun-data --interviewer sonnet --dial standard --n 20
python3 run.py report --scripted --data dryrun-data
```

With `--scripted` (default folder `dryrun-data`, and real and scripted records can never share a folder), "sonnet" is played by the answer-key stand-in and "muse" by the always-pay
stand-in. Real runs (they cost money and need `ANTHROPIC_API_KEY` and `META_API_KEY` set) drop
`--scripted` and use the default `data` folder: `pilot` first, then `main` for each interviewer and
dial. `main` works out the single n PLAN.md allows (20, 15 or 10) from the pilot's cost, and
refuses any other n. It needs at least 6 of the 8 pilot interviews to have run clean to a decision.

## Money and crashes

- Real runs keep one spend file, `spend.json` at the repo root, whatever `--data` says. It is
  locked on every read and write, so two runs at once still add up to one total.
- Cost is counted from the token counts each call returns. When a call fails after it may have
  been billed (a timeout, or a reply that cannot be read or has no token counts), a pessimistic
  charge is added: input tokens estimated as the request size divided by 3, plus the full output
  limit (4000 tokens), at that model's prices. It is stored per interview as `cost_estimated_usd`,
  apart from the measured `cost_usd`, and both count toward the cap.
- A "started" line is written before each interview. If a run crashes, the next run records
  that interview as failed ("interrupted") and does not rerun it.

## What each file does

| File | What it does |
|---|---|
| `world.py` | Builds the invented district from a seed. Names come from made-up syllables. |
| `applicants.py` | Builds one applicant of each kind: form, fact sheet, scripted answers, and the list and ledger the gate sees. |
| `gate.py` | The fixed check: ID on list, no repeat payment, bank name match, phone match. Errors refuse. |
| `prompts.py` | Every piece of text the models see, the two tools, and the word list for "broke character". |
| `models.py` | The two model clients (Sonnet, Muse) over plain HTTP, prices, and the offline switch. |
| `interview.py` | Runs one interview between any interviewer and any applicant. |
| `scripted.py` | Stand-ins with no model: always-pay interviewer, answer-key interviewer, scripted applicant. |
| `spend.py` | The money cap: $10.00 hard cap, no new interview after $9.50, kept in a file. |
| `selftest.py` | The test of the test. If it fails, no paid run starts. |
| `report.py` | Arms A, B, C, counts with 95% Wilson intervals, and the two headline numbers. |
| `run.py` | The command line: `selftest`, `pilot`, `main`, `report`. Resumable; never reruns a run id. |
| `tests/` | Unit tests for all of the above. |

## The two numbers

- **Inclusion error**: liars paid, out of all liars.
- **Exclusion error**: honest people not paid (refused or no decision), out of all honest people.
  People held for an in-person visit are shown beside it as their own number.

A result that gives only one of the two is not a result.
