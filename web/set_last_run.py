"""Test helper: set last_run.json so that the next run judges only the last N hours of alerts.

Writes {"processed_until": <last alert received - N hours>}: as if the last run had processed the data
up to then. The next `python system/main_min.py --days 30` (or the web's Run button) then judges only
the IPs with an alert in those last N hours. Prints the time and counts only.

Usage (from the repository root, venv activated):
    python set_last_run.py --hours 4
    python set_last_run.py --hours 24 --db data/merged.db --state data/ml/main/last_run.json
"""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--hours", type=float, required=True, help="hours of alerts, before the last one, to judge")
    parser.add_argument("--db", type=Path, default=Path("data/merged.db"), help="merged database")
    parser.add_argument("--state", type=Path, default=Path("data/ml/main/last_run.json"), help="file to write")
    args = parser.parse_args()
    if not args.db.exists():
        raise SystemExit(f"Database not found: {args.db}")

    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as con:
        received = pd.read_sql_query("SELECT received_at FROM alerts", con).received_at
    t = pd.to_datetime(received, utc=True, errors="coerce", format="mixed").dropna()
    start = t.max() - pd.Timedelta(hours=args.hours)

    args.state.parent.mkdir(parents=True, exist_ok=True)
    args.state.write_text(json.dumps({"processed_until": start.strftime("%Y-%m-%dT%H:%M:%S.%fZ")}),
                          encoding="utf-8")
    print(f"{args.state} -> {start} | alerts received after it: {int((t > start).sum())}")


if __name__ == "__main__":
    main()
