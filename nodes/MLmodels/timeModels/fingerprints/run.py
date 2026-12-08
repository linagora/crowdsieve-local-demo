"""Time model 1: temporal fingerprints of attacking IPs, to find low-and-slow attackers.

Pipeline: load alerts -> fingerprints per IP -> clustering + score -> JSON for the aggregator.

Usage (from the repository root):
    python -m nodes.MLmodels.timeModels.fingerprints.run
"""

import argparse
from pathlib import Path

from ..common.json_writer import data_period, to_json, write_json
from ..common.preprocessing import load_alerts, load_banned_ips, load_coverage
from .clustering import apply_model
from .config import DATA_DIR, TAU_S
from .features import fingerprints
from .report import to_records


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR, help="folder with merged.db")
    parser.add_argument("--tau", type=int, default=TAU_S, help="episode threshold in seconds")
    parser.add_argument("--output", type=Path, default=None,
                        help="default: <data-dir>/time_fingerprints.json")
    args = parser.parse_args()
    db = args.data_dir / "merged.db"

    alerts = load_alerts(db)
    coverage = load_coverage(args.data_dir / "merged_coverage.csv")

    f = apply_model(fingerprints(alerts, coverage, args.tau))
    f["banned"] = f.index.isin(load_banned_ips(db))  # context only, not a label: SSH scenarios never ban
    f = f.round(3).sort_values("score", ascending=False)

    output = args.output or args.data_dir / "time_fingerprints.json"
    records = to_records(f, data_period(coverage))
    write_json(records, output)

    print(f"{len(f):,} IPs checked, {f.measurable.sum():,} with a measurable rhythm, {f.flag.sum()} flagged")
    print("\nIPs per cluster (-1 = noise):")
    print(f.cluster.dropna().astype(int).value_counts().sort_index().to_string())
    print("\nTop 3:")
    print(to_json(records[:3]))
    print(f"\nWritten to {output}")


if __name__ == "__main__":
    main()
