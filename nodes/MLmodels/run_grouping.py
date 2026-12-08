"""Run the Grouping model on a CrowdSieve database and write its JSON output (one object per IP).

The model itself (Isolation Forest per /24 and ASN, username campaign graph, summaries) is in
model_grouping.py; this script only reads the arguments, writes the file and prints counts.

The output contains real IPs: it is written under data/ (not committed). Only counts are printed.

By default all the alerts of data/merged.db (made by merge_dbs.py) are used. --since, --until and
--days select a time range (the data is fixed: --days counts back from the last alert, not from now).

Usage (from the repository root, venv activated):
    python nodes/MLmodels/run_grouping.py
    python nodes/MLmodels/run_grouping.py --days 30
    python nodes/MLmodels/run_grouping.py --since 2026-10-01 --until 2026-11-01 --out data/ml/grouping_oct
    python nodes/MLmodels/run_grouping.py --db crowdsieve_10.db --no-asn --no-graph
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))  # allow `python nodes/MLmodels/run_grouping.py`

from nodes.MLmodels.model_grouping import build  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "merged.db", help="source SQLite database")
    parser.add_argument("--since", help="only use alerts received at or after this time (ISO, UTC)")
    parser.add_argument("--until", help="only use alerts received before this time (ISO, UTC)")
    parser.add_argument("--days", type=float, help="only use the last N days before the last alert")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "ml" / "grouping", help="output folder")
    parser.add_argument("--no-asn", action="store_true", help="leave the ASN level out")
    parser.add_argument("--no-graph", action="store_true", help="leave the username campaign graph out")
    args = parser.parse_args()

    if not args.db.exists():
        raise SystemExit(f"Database not found: {args.db}")
    outputs, s = build(args.db, args.until, use_asn=not args.no_asn, use_graph=not args.no_graph,
                       since=args.since, days=args.days)
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / "grouping_output.json"
    path.write_text(json.dumps(outputs, ensure_ascii=False, indent=1), encoding="utf-8")

    # Counts only
    print(f"Period: {s['days']:.1f} days")
    print(f"IPs: {s['ips']}, flagged: {s['flagged']}")
    print(f"  no /24 (not IPv4): {s['no_subnet']}, /24 not scored (1 IP): {s['subnet_not_scored']}")
    for name, n in s["networks"].items():
        print(f"{name}: {n['units']}, scored: {n['scored']}, unusual: {n['unusual']} ({n['unusual_ips']} IPs), "
              f"ban_flag: {n['ban_flag']}")
    print(f"Bans: IPs with a ban: {s['banned_ips']}, still banned at the end: {s['banned_at_end']}, "
          f"carried alerts: {s['carried']:,.0f} (seen: {s['seen']:,})")
    if not args.no_graph:
        print(f"Campaign graph: {s['linked']} IPs linked in {s['campaigns']} campaigns; "
              f"never-banned IPs linked to a banned IP: {s['never_banned_linked']}")
    print(f"Written to {path}")


if __name__ == "__main__":
    main()
