"""Minimal pipeline: run the three models on one time range and aggregate their outputs per IP.
This is temporary main to show how the model entrypoints and aggregation can be called
Before (from the repository root, venv activated):
  1. python nodes/MLmodels/merge_dbs.py
       -> data/merged.db and data/merged_coverage.csv (the time model reads it next to the db)
  2. PYTHONPATH=nodes/MLmodels python nodes/MLmodels/indivModel/train.py --data-dir data --outdir data/ml/indiv_model
       -> the trained indiv model (only when it must be trained again)
  3. python -m nodes.MLmodels.timeModels.survival.train
       -> data/survival_rsf.joblib (only when it must be trained again)
  5. python system/main_min.py --days 30
       -> data/ml/main/aggregated.json and decisions.json (real IPs: never commit them, never paste them)

IPs to judge: the IPs flagged by at least one model that have a new alert since the last run. The end
of the data of each run is saved in data/ml/main/last_run.json and read by the next run (first run:
no file, every flagged IP is judged). --new-since TIME gives that time by hand instead (e.g. to replay
the past); the file is then left unchanged.

Only counts are printed. --show-first prints the first IP object given to the agent: real data, look
at it yourself and do not paste it anywhere.
"""

import argparse
import json
import sqlite3
import sys
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # allow `python system/main_min.py`

from nodes.Aggregation.aggregate import aggregate, model_notes, normalize_ip  # noqa: E402
from nodes.MLmodels.grouping.run_grouping import run as run_grouping  # noqa: E402
from nodes.MLmodels.indivModel.run_indiv import run as run_indiv  # noqa: E402
from nodes.MLmodels.timeModels.fingerprints.run_time import run as run_time  # noqa: E402


def _utc(value) -> pd.Timestamp:
    t = pd.Timestamp(value)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def received_alerts(db_path, until=None) -> pd.DataFrame:
    """IP (as stored) and reception time of every alert received before until."""
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)) as con:
        rows = pd.read_sql_query(
            "SELECT coalesce(source_ip, CASE WHEN lower(source_scope) = 'ip' THEN source_value END) AS ip, "
            "received_at FROM alerts", con)
    rows["received"] = pd.to_datetime(rows.received_at, utc=True, errors="coerce", format="mixed")
    rows = rows.dropna(subset=["received"])
    return rows[rows.received < _utc(until)] if until else rows


# Time of the last run: the end of the data it processed (not now(): the data can be a snapshot)
def read_last_run(state: Path) -> str | None:
    if not state.exists():
        return None
    return json.loads(state.read_text(encoding="utf-8"))["processed_until"]


def save_last_run(state: Path, processed_until: pd.Timestamp) -> None:
    """Written only at the end of a run that went through, through a temporary file (never half written)."""
    state.parent.mkdir(parents=True, exist_ok=True)
    tmp = state.with_name(state.name + ".tmp")
    tmp.write_text(json.dumps({"processed_until": processed_until.strftime("%Y-%m-%dT%H:%M:%S.%fZ")}),
                   encoding="utf-8")
    tmp.replace(state)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "merged.db", help="merged database")
    parser.add_argument("--since", help="start of the time range (ISO, UTC)")
    parser.add_argument("--until", help="end of the time range, excluded (ISO, UTC)")
    parser.add_argument("--days", type=float, help="only the last N days before the last alert")
    parser.add_argument("--new-since", help="judge the IPs with an alert received at or after this time "
                                            "(ISO, UTC), instead of the time saved by the last run")
    parser.add_argument("--state", type=Path, default=ROOT / "data" / "ml" / "main" / "last_run.json",
                        help="file with the end of the data of the last run")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "ml" / "main", help="output folder")
    parser.add_argument("--show-first", action="store_true",
                        help="print the first IP object given to the agent (real data: do not paste it)")
    args = parser.parse_args()

    # Alerts that are new since the last run (or since --new-since)
    start = time.perf_counter()
    new_since = args.new_since or read_last_run(args.state)
    received = received_alerts(args.db, args.until)
    if received.empty:
        sys.exit("No alert in the database before until")

    # 0. IPs with a new alert since the last run. Checked before the models: they only need the
    # reception times, so a run with nothing new stops here instead of running the models for nothing.
    new_ips = None
    if new_since:
        # the saved time is the last alert already seen: strictly after it; --new-since: at or after
        new = received[received.received > _utc(new_since)] if not args.new_since \
            else received[received.received >= _utc(new_since)]
        new_ips = {ip for ip in new.ip.map(normalize_ip) if ip}
        print(f"New alerts since {new_since}: {len(new)}, from {len(new_ips)} IPs", flush=True)
        if not new_ips:
            # last_run.json is left as it is: nothing after it was processed
            print("Nothing new: models and agents not run")
            print(f"Total: {time.perf_counter() - start:.1f} s")
            return
    else:
        print("No last run: every flagged IP is judged", flush=True)

    # 1. models: same database and time range for each
    period = (args.db, args.since, args.until, args.days)
    outputs = {}
    for name, run in (("grouping", run_grouping), ("indiv", run_indiv), ("time", run_time)):
        t0 = time.perf_counter()
        outputs[name] = run(*period)
        print(f"{name:10} ran in {time.perf_counter() - t0:.1f} s", flush=True)

    # 2. aggregation: one object per IP
    t0 = time.perf_counter()
    notes = model_notes(outputs, args.until)
    ips = aggregate(outputs)
    print(f"{'aggregation':10} ran in {time.perf_counter() - t0:.1f} s", flush=True)

    # 3. output (real IPs: file only)
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / "aggregated.json"
    path.write_text(json.dumps({"models": notes, "ips": ips}, ensure_ascii=False, indent=1), encoding="utf-8")

    # Display, Counts only
    for name, n in notes.items():
        print(f"{name:10} {n['ips_checked']:>7} IPs, {n['ips_flagged']:>6} flagged")
    by_flags = Counter(a["n_flags"] for a in ips)
    print(f"Aggregated: {len(ips)} IPs; flagged by k models: "
          + ", ".join(f"{k}: {by_flags[k]}" for k in sorted(by_flags)))
    print(f"Written to {path}")

    # 4. IPs to judge: flagged by at least one model, with a new alert since the last run.
    # The models were run on all the IPs of the range (they compare them); only these go to the agent.
    to_decide = [item for item in ips if item["n_flags"] >= 1]
    if new_ips is not None:
        to_decide = [item for item in to_decide if item["ip"] in new_ips]
    print(f"IPs to judge: {len(to_decide)}")

    # 5. agents: ban or not (decision agent) -> how long (survival model) -> final duration (review agent)
    if to_decide:
        from system.ban import judge  # imported here: the agents need .env, the models above do not
        decisions = judge(period, to_decide, notes)
        (args.out / "decisions.json").write_text(json.dumps(decisions, ensure_ascii=False, indent=1),
                                                 encoding="utf-8")
        print(f"Decisions: {len(decisions)} of {len(to_decide)} IPs, "
              f"banned: {sum(d['ban'] for d in decisions)} -> {args.out / 'decisions.json'}")

    # Until the agent exists: what it would get first
    if args.show_first and to_decide:
        print("\nFirst input of the agent:")
        print(json.dumps([to_decide[0]], ensure_ascii=False, indent=1))

    # 6. the run went through: the next run judges the alerts received after this one's data
    if not args.new_since:
        processed_until = received.received.max()
        save_last_run(args.state, processed_until)
        print(f"Last run saved to {args.state}")
    print(f"Total: {time.perf_counter() - start:.1f} s")


if __name__ == "__main__":
    main()
