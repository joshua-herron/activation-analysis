"""Summarize activation in a fictional appointment service using local SQLite."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
import json
import math
from pathlib import Path
import sqlite3
from statistics import median
import sys

VALID_KINDS = {"start", "select", "confirm"}
REQUIRED_FIELDS = {"event_id", "entrant", "kind", "at"}
WINDOW_QUERY = """
WITH first_starts AS (
    SELECT entrant, MIN(at) AS start_at
    FROM events
    WHERE kind = 'start' AND at <= :cutoff
    GROUP BY entrant
), cohort AS (
    SELECT w.name, s.entrant, s.start_at, s.start_at + :duration AS deadline
    FROM first_starts AS s
    JOIN windows AS w ON s.start_at >= w.start_at AND s.start_at < w.end_at
)
SELECT c.name, c.entrant, c.start_at, c.deadline,
       (
           SELECT MIN(e.at)
           FROM events AS e
           WHERE e.entrant = c.entrant AND e.kind = 'select'
             AND e.at BETWEEN c.start_at AND c.deadline AND e.at <= :cutoff
       ) AS select_at,
       (
           SELECT MIN(e.at)
           FROM events AS e
           WHERE e.entrant = c.entrant AND e.kind = 'confirm'
             AND e.at BETWEEN c.start_at AND c.deadline AND e.at <= :cutoff
             AND EXISTS (
                 SELECT 1 FROM events AS selection
                 WHERE selection.entrant = c.entrant AND selection.kind = 'select'
                   AND selection.at BETWEEN c.start_at AND e.at
             )
       ) AS confirm_at
FROM cohort AS c
ORDER BY c.start_at, c.entrant;
"""


def utc_seconds(value: str) -> int:
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%S%z")
    except (ValueError, TypeError) as error:
        raise ValueError("Timestamps must be ISO 8601 UTC, ending in Z") from error
    if not value.endswith("Z") or parsed.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        raise ValueError("Use a whole-second UTC timestamp with the form YYYY-MM-DDTHH:MM:SSZ")
    return int(parsed.timestamp())


def read_events(path: Path) -> tuple[list[tuple[str, str, str, int]], int]:
    accepted: dict[str, tuple[str, str, str, int]] = {}
    duplicates = 0
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if set(reader.fieldnames or ()) != REQUIRED_FIELDS or len(reader.fieldnames or ()) != len(REQUIRED_FIELDS):
            raise ValueError("Expected exactly event_id, entrant, kind and at CSV columns")
        for line, row in enumerate(reader, start=2):
            event_id, entrant, kind, at = (row[k] for k in ("event_id", "entrant", "kind", "at"))
            if None in row or not event_id or not entrant or kind not in VALID_KINDS:
                raise ValueError(f"Invalid event row {line}")
            record = (event_id, entrant, kind, utc_seconds(at))
            if event_id in accepted:
                if accepted[event_id] != record:
                    raise ValueError(f"Conflicting event ID on row {line}")
                duplicates += 1
            else:
                accepted[event_id] = record
    return list(accepted.values()), duplicates


def read_windows(config: dict) -> list[tuple[str, int, int]]:
    windows = sorted(
        ((str(window["name"]), utc_seconds(window["start"]), utc_seconds(window["end"]))
         for window in config["windows"]),
        key=lambda window: window[1],
    )
    names = {name for name, _, _ in windows}
    if not windows or "" in names or len(names) != len(windows):
        raise ValueError("Supply at least one uniquely named observation window")
    for index, (name, start, end) in enumerate(windows):
        if start >= end:
            raise ValueError(f"{name} must end after it starts")
        if index and start < windows[index - 1][2]:
            raise ValueError("Observation windows must be non-overlapping")
    return windows


def wilson(successes: int, eligible: int) -> list[float] | None:
    if not eligible:
        return None
    z = 1.959963984540054
    p = successes / eligible
    factor = 1 + z * z / eligible
    location = (p + z * z / (2 * eligible)) / factor
    radius = z * math.sqrt(p * (1 - p) / eligible + z * z / (4 * eligible * eligible)) / factor
    return [round(max(0, location - radius) * 100, 1),
            round(min(1, location + radius) * 100, 1)]


def summarize(events_path: Path, config: dict) -> dict:
    events, retries = read_events(events_path)
    windows = read_windows(config)
    cutoff = utc_seconds(config["observed_through"])
    minutes = config["activation_minutes"]
    if type(minutes) is not int or minutes <= 0:
        raise ValueError("activation_minutes must be a positive integer")
    with sqlite3.connect(":memory:") as connection:
        connection.executescript("""
            CREATE TABLE events(id TEXT PRIMARY KEY, entrant TEXT, kind TEXT, at INTEGER);
            CREATE INDEX participation_order ON events(entrant, kind, at);
            CREATE TABLE windows(name TEXT PRIMARY KEY, start_at INTEGER, end_at INTEGER);
        """)
        connection.executemany("INSERT INTO events VALUES (?, ?, ?, ?)", events)
        connection.executemany("INSERT INTO windows VALUES (?, ?, ?)", windows)
        rows = connection.execute(WINDOW_QUERY, {"cutoff": cutoff, "duration": minutes * 60}).fetchall()

    groups = {name: {
        "window": name, "eligible": 0, "activated": 0, "incomplete_observation": 0,
        "no_selection": 0, "no_confirmation": 0, "elapsed": [],
    } for name, _, _ in windows}
    for name, entrant, start, deadline, selected, confirmed in rows:
        group = groups[name]
        if deadline > cutoff:
            group["incomplete_observation"] += 1
            continue
        group["eligible"] += 1
        if confirmed is not None:
            group["activated"] += 1
            group["elapsed"].append((confirmed - start) / 60)
        elif selected is None:
            group["no_selection"] += 1
        else:
            group["no_confirmation"] += 1

    window_rows = list(groups.values())
    first = window_rows[0]
    baseline = first["activated"] / first["eligible"] if first["eligible"] else None
    for row in window_rows:
        eligible, completed = row["eligible"], row["activated"]
        rate = completed / eligible if eligible else None
        elapsed = row.pop("elapsed")
        row["rate_percent"] = round(rate * 100, 1) if rate is not None else None
        row["wilson_95_percent"] = wilson(completed, eligible)
        row["median_completion_minutes"] = round(median(elapsed), 1) if elapsed else None
        row["difference_from_first_pp"] = (
            round((rate - baseline) * 100, 1) if baseline is not None and rate is not None else None
        )
    return {
        "study": "Independent demonstration with synthetic appointment events",
        "activation_minutes": minutes,
        "observed_through": config["observed_through"],
        "duplicate_input_rows": retries,
        "windows": window_rows,
    }


def csv_row(row: dict) -> dict:
    """Split the interval into two columns so spreadsheets read it as numbers."""
    flat = {key: value for key, value in row.items() if key != "wilson_95_percent"}
    low, high = row["wilson_95_percent"] or (None, None)
    flat["wilson_95_low"], flat["wilson_95_high"] = low, high
    return flat


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("events", type=Path)
    parser.add_argument("windows", type=Path)
    parser.add_argument("--csv", action="store_true", help="print the window summary as CSV")
    args = parser.parse_args()
    try:
        config = json.loads(args.windows.read_text(encoding="utf-8"))
        report = summarize(args.events, config)
        if args.csv:
            rows = [csv_row(row) for row in report["windows"]]
            writer = csv.DictWriter(sys.stdout, fieldnames=rows[0].keys(), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        else:
            print(json.dumps(report, indent=2))
    except (ValueError, TypeError, KeyError, OSError) as error:
        print(f"Invalid input: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
