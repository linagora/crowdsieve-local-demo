"""Entry point of time model 1 (fingerprints) for the pipeline: run(db_path, since, until, days).

Time range: alerts with since <= start_at < until, then only the last `days` days before the last
alert (no now()). The coverage periods are cut to the same range, and decisions made after `until`
do not count as "already banned". Without a range, the output is the same as run.py's.

Usage (from the repository root, venv activated):
    python nodes/MLmodels/timeModels/fingerprints/run_time.py --days 30
    from nodes.MLmodels.timeModels.fingerprints.run_time import run
"""

import argparse
import json
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))  # allow `python nodes/MLmodels/timeModels/fingerprints/run_time.py`

from nodes.MLmodels.timeModels.common.json_writer import data_period, to_json  # noqa: E402
from nodes.MLmodels.timeModels.common.preprocessing import (  # noqa: E402
    load_alerts, load_coverage, read_only, to_ip)
from nodes.MLmodels.timeModels.fingerprints.clustering import apply_model  # noqa: E402
from nodes.MLmodels.timeModels.fingerprints.config import TAU_S  # noqa: E402
from nodes.MLmodels.timeModels.fingerprints.features import fingerprints  # noqa: E402
from nodes.MLmodels.timeModels.fingerprints.report import to_records  # noqa: E402


def _utc(value) -> pd.Timestamp:
    t = pd.Timestamp(value)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def _banned_ips(db_path: Path, until: str | None) -> set:
    """As common.preprocessing.load_banned_ips, but only the decisions made before `until`."""
    with read_only(db_path) as con:
        d = pd.read_sql_query("SELECT value, created_at FROM decisions WHERE lower(scope) = 'ip'", con)
    if until:
        d = d[pd.to_datetime(d.created_at, utc=True, errors="coerce", format="mixed") < _utc(until)]
    return set(d.value.map(to_ip).dropna())

# entry point for the pipeline: run(db_path, since, until, days) -> list of dicts
def run(db_path, since: str | None = None, until: str | None = None, days: float | None = None,
        tau_s: int = TAU_S) -> list[dict]:
    """One dict per IP with an alert in the time range, in the shared format (as run.py writes them)."""
    db_path = Path(db_path)
    alerts = load_alerts(db_path)

    # time range: since <= start < until
    lo = _utc(since) if since else None
    hi = _utc(until) if until else None
    if lo is not None:
        alerts = alerts[alerts.t >= lo]
    if hi is not None:
        alerts = alerts[alerts.t < hi]
    if days and not alerts.empty:
        from_days = alerts.t.max() - pd.Timedelta(days=float(days))
        lo = from_days if lo is None else max(lo, from_days)
        alerts = alerts[alerts.t >= lo]
    if alerts.empty:
        return []

    # coverage periods: cut to the same range, and only those that overlap it
    coverage = [(s if lo is None else max(s, lo), e if hi is None else min(e, hi))
                for s, e in load_coverage(db_path.parent / "merged_coverage.csv")
                if (lo is None or e > lo) and (hi is None or s < hi)]

    # Same steps as run.py 
    f = apply_model(fingerprints(alerts, coverage, tau_s))
    f["banned"] = f.index.isin(_banned_ips(db_path, until))
    f = f.round(3).sort_values("score", ascending=False)
    records = to_records(f, data_period(coverage))
    return json.loads(to_json(records))  # numpy values -> plain Python, as in the JSON file


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "merged.db",
                        help="merged database (merged_coverage.csv must be next to it)")
    parser.add_argument("--since", help="only use alerts that started at or after this time (ISO, UTC)")
    parser.add_argument("--until", help="only use alerts that started before this time (ISO, UTC)")
    parser.add_argument("--days", type=float, help="only use the last N days before the last alert")
    parser.add_argument("--tau", type=int, default=TAU_S, help="episode threshold in seconds")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "ml" / "time", help="output folder")
    args = parser.parse_args()
    if not args.db.exists():
        raise SystemExit(f"Database not found: {args.db}")

    t0 = time.perf_counter()
    outputs = run(args.db, args.since, args.until, args.days, args.tau)
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / "time_output.json"
    path.write_text(json.dumps(outputs, ensure_ascii=False, indent=1), encoding="utf-8")
    # Counts only
    print(f"IPs checked: {len(outputs)}, flagged: {sum(o['flag'] for o in outputs)} "
          f"({time.perf_counter() - t0:.1f} s)")
    print(f"Written to {path}")


if __name__ == "__main__":
    main()
