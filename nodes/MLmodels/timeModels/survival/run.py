"""Time model 2: load the trained forest -> ban length per IP -> JSON for the aggregator.

For each IP, the prediction starts at the end of its last visit: when will it come back, so how
long should a ban last? flag = the recommended ban is longer than today's.

Time range, as the other models: only alerts before `until` are used (never the future). since and
days choose which IPs get a result (those with a visit in the range); their earlier visits are
still used, since the forest needs each IP's history.

Usage (from the repository root, after survival.train):
    python -m nodes.MLmodels.timeModels.survival.run --days 30
    from nodes.MLmodels.timeModels.survival.run import run
    run("data/merged.db", until="2026-11-01", ips=["192.0.2.10"])   # e.g. the IPs the agent bans
"""

import argparse
import json
from collections import Counter
from pathlib import Path

import pandas as pd

from ..common.json_writer import data_period, to_json, write_json
from ..common.preprocessing import load_alerts, load_coverage, to_ip
from .ban_policy import ban_lengths
from .config import BAN_OPTIONS_H, DATA_DIR, MODEL_FILE, TAU_S, TODAY_BAN_H
from .dataset import visits
from .model import load, prob_back_by
from .report import to_records


def utc(value) -> pd.Timestamp:
    t = pd.Timestamp(value)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def run(db_path, since: str | None = None, until: str | None = None, days: float | None = None,
        ips: list | None = None) -> list[dict]:
    """One dict per IP with a visit in the time range (only `ips` if given), in the shared format."""
    db_path = Path(db_path)
    bundle = load(db_path.parent / MODEL_FILE)
    alerts = load_alerts(db_path)
    hi = utc(until) if until else None
    if hi is not None:
        alerts = alerts[alerts.t < hi]
    if alerts.empty:
        return []

    # coverage periods cut at `until`: we stop watching there
    coverage = [(s, e if hi is None else min(e, hi))
                for s, e in load_coverage(db_path.parent / "merged_coverage.csv") if hi is None or s < hi]
    v = visits(alerts, coverage, TAU_S)
    last = v.groupby("ip").tail(1).copy()  # rows are sorted by ip then start: last visit of each IP

    # IPs to give a result for: a visit in the range, and among `ips` if given
    lo = utc(since) if since else None
    if days:
        from_days = alerts.t.max() - pd.to_timedelta(days, unit="D")
        lo = from_days if lo is None else max(lo, from_days)
    if lo is not None:
        last = last[last.end >= lo]
    if ips is not None:
        last = last[last.ip.isin({to_ip(ip) for ip in ips})]
    if last.empty:
        return []

    p = prob_back_by(bundle["rsf"], last, BAN_OPTIONS_H)  # P(back by each ban option), 4 h ... 7 days
    last["ban_h"] = ban_lengths(p, last, bundle["lam"])
    col = {h: BAN_OPTIONS_H.index(h) for h in (4, 24, 168)}
    last["p_4h"], last["p_24h"], last["p_7d"] = p[:, col[4]], p[:, col[24]], p[:, col[168]]
    last = last.round(3).sort_values("p_24h", ascending=False)
    return json.loads(to_json(to_records(last, data_period(coverage))))  # numpy values -> plain Python


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=DATA_DIR / "merged.db",
                        help="merged database (merged_coverage.csv and the model must be next to it)")
    parser.add_argument("--since", help="only IPs with a visit at or after this time (ISO, UTC)")
    parser.add_argument("--until", help="only use alerts that started before this time (ISO, UTC)")
    parser.add_argument("--days", type=float, help="only IPs with a visit in the last N days before the last alert")
    parser.add_argument("--output", type=Path, default=None, help="default: ban_duration.json next to the db")
    args = parser.parse_args()

    records = run(args.db, args.since, args.until, args.days)
    output = args.output or args.db.parent / "ban_duration.json"
    write_json(records, output)

    hours = [r["evidence"]["recommended_ban_hours"] for r in records]
    print(f"{len(records):,} IPs | longer ban than today ({TODAY_BAN_H} h) recommended for "
          f"{sum(h > TODAY_BAN_H for h in hours):,}")
    print("Recommended ban lengths (hours: IPs):", dict(Counter(sorted(hours))))
    print(f"Written to {output}")


if __name__ == "__main__":
    main()
