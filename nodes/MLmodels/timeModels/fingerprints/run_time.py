"""Time model 1: temporal fingerprints of attacking IPs, to find low-and-slow attackers.

Time range: alerts with since <= start < until, then only the last `days` days before the last
alert (no now()). The coverage periods are cut to the same range, and decisions made after `until`
do not count as "already banned". Without a range, all the data is used.

Usage (from the repository root):
    python -m nodes.MLmodels.timeModels.fingerprints.run_time --days 30
"""

import argparse
import json
import time
from pathlib import Path

import pandas as pd

from ..common.json_writer import data_period, to_json, write_json
from ..common.preprocessing import load_alerts, load_banned_ips, load_coverage
from .clustering import apply_model
from .config import DATA_DIR, TAU_S
from .features import fingerprints
from .report import to_records


def utc(value) -> pd.Timestamp:
    t = pd.Timestamp(value)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def run(db_path, since: str | None = None, until: str | None = None, days: float | None = None,
        tau_s: int = TAU_S) -> list[dict]:
    """One dict per IP with an alert in the time range, in the shared format."""
    db_path = Path(db_path)
    alerts = load_alerts(db_path)

    # time range: since <= start < until, then the last `days` days
    lo = utc(since) if since else None
    hi = utc(until) if until else None
    if lo is not None:
        alerts = alerts[alerts.t >= lo]
    if hi is not None:
        alerts = alerts[alerts.t < hi]
    if days and not alerts.empty:
        from_days = alerts.t.max() - pd.to_timedelta(days, unit="D")
        lo = from_days if lo is None else max(lo, from_days)
        alerts = alerts[alerts.t >= lo]
    if alerts.empty:
        return []

    # coverage periods: cut to the same range, and only those that overlap it
    coverage = [(s if lo is None else max(s, lo), e if hi is None else min(e, hi))
                for s, e in load_coverage(db_path.parent / "merged_coverage.csv")
                if (lo is None or e > lo) and (hi is None or s < hi)]

    f = apply_model(fingerprints(alerts, coverage, tau_s))
    f["banned"] = f.index.isin(load_banned_ips(db_path, hi))  # context only, not a label: SSH scenarios never ban
    f = f.round(3).sort_values("score", ascending=False)
    return json.loads(to_json(to_records(f, data_period(coverage))))  # numpy values -> plain Python


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=DATA_DIR / "merged.db",
                        help="merged database (merged_coverage.csv must be next to it)")
    parser.add_argument("--since", help="only use alerts that started at or after this time (ISO, UTC)")
    parser.add_argument("--until", help="only use alerts that started before this time (ISO, UTC)")
    parser.add_argument("--days", type=float, help="only use the last N days before the last alert")
    parser.add_argument("--tau", type=int, default=TAU_S, help="episode threshold in seconds")
    parser.add_argument("--output", type=Path, default=DATA_DIR / "ml" / "time" / "time_output.json")
    args = parser.parse_args()
    if not args.db.exists():
        raise SystemExit(f"Database not found: {args.db}")

    t0 = time.perf_counter()
    records = run(args.db, args.since, args.until, args.days, args.tau)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(records, args.output)

    print(f"{len(records):,} IPs checked, {sum(r['flag'] for r in records)} flagged "
          f"({time.perf_counter() - t0:.1f} s)")
    print(f"Written to {args.output}")


if __name__ == "__main__":
    main()
