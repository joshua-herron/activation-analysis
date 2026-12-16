# Activation analysis

A reproducible cohort analysis in Python and SQLite. It groups people by when they first started, checks whether they finished a two-step activation within a fixed window and reports each group's rate with an uncertainty interval and a reason for every person who didn't activate.

## Why this exists

My Spring 2026 senior design study at Kennesaw State measured activation in a real app across three observation windows. The hard parts were the same ones this sample handles: deciding who counts, deciding when someone has had enough time to succeed, and keeping small groups from looking more certain than they are.

This repository rebuilds that kind of analysis on a different, invented product: an appointment service where activation means choosing a time slot and then confirming it within six hours. **All of the data is synthetic.** None of it comes from the study, and the numbers below are not the study's results.

## How it works

1. Events are loaded from CSV into an in-memory SQLite database. An exact duplicate row counts once. Two rows that share an event ID but differ are rejected.
2. Each person belongs to the window that contains their **first** start. Starting again later doesn't move them.
3. A person is **eligible** only if their full six hours ended before the data did. Someone who started near the cutoff is reported as incomplete observation, even if they've already succeeded, so every window applies the same rule.
4. A person is **activated** if a slot selection and then a confirmation both happen inside their window, in that order.
5. Every eligible person who didn't activate is assigned a reason: no selection, or a selection with no confirmation. The counts always add back up to the eligible total.

The report includes 95% Wilson intervals, which behave better than the textbook normal interval with groups this small, plus median time to activation and each window's difference from the first one in percentage points.

## Run it

Requires Python 3.9 or later. It uses only the standard library.

```sh
python3 -m unittest -v
python3 analyze.py fixtures/appointments.csv fixtures/windows.json
python3 analyze.py fixtures/appointments.csv fixtures/windows.json --csv
```

| Synthetic window | Eligible | Activated | Rate | 95% Wilson interval |
|---|---:|---:|---:|---:|
| Baseline | 6 | 3 | 50.0% | 18.8–81.2% |
| Reminder | 8 | 6 | 75.0% | 40.9–92.9% |
| Revised reminder | 5 | 3 | 60.0% | 23.1–88.2% |

One more person started in the last window but hadn't had six hours when the data ended, so they're reported as incomplete rather than counted as a failure.

## Reading the output

The intervals overlap heavily. With six, eight and five people, the jump from 50% to 75% is the kind of difference that could come from chance, and the windows ran one after another rather than side by side, so anything else that changed between them is mixed in. A result like this is a reason to look more closely at timing and at where people stopped. It doesn't establish that the reminder worked, and it doesn't rule that out.

## Files

- `analyze.py` has the SQL, the counting and the command-line interface.
- `fixtures/appointments.csv` and `fixtures/windows.json` are the synthetic events and the three windows.
- `test_analysis.py` checks the hand-counted totals, ordering and window boundaries, duplicate handling, overlapping windows and the CSV output.

## About this repository

I wrote this with AI assistance in December 2026 as a portfolio demonstration. It isn't the code or data from my senior design study. MIT licensed.
