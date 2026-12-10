"""Time model 2: load the trained forest -> ban length per IP -> JSON for the aggregator.

For each IP, the prediction starts at the end of its last visit: when will it come back, so how
long should a ban last? flag = the recommended ban is longer than today's.

Usage (from the repository root, after survival.train):
    python -m nodes.MLmodels.timeModels.survival.run
"""

import argparse
from pathlib import Path

import numpy as np

from ..common.json_writer import data_period, to_json, write_json
from ..common.preprocessing import load_alerts, load_coverage
from .ban_policy import ban_lengths
from .config import BAN_OPTIONS_H, DATA_DIR, MODEL_FILE, TAU_S, TODAY_BAN_H
from .dataset import visits
from .model import load, prob_back_by
from .report import to_records


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR, help="folder with merged.db and the model")
    parser.add_argument("--output", type=Path, default=None, help="default: <data-dir>/ban_duration.json")
    args = parser.parse_args()
    bundle = load(args.data_dir / MODEL_FILE)

    coverage = load_coverage(args.data_dir / "merged_coverage.csv")
    v = visits(load_alerts(args.data_dir / "merged.db"), coverage, TAU_S)
    last = v.groupby("ip").tail(1).copy()  # rows are sorted by ip then start: last visit of each IP

    p = prob_back_by(bundle["rsf"], last, BAN_OPTIONS_H)  # P(back by each ban option), 4 h ... 7 days
    last["ban_h"] = ban_lengths(p, last, bundle["lam"])
    col = {h: BAN_OPTIONS_H.index(h) for h in (4, 24, 168)}
    last["p_4h"], last["p_24h"], last["p_7d"] = p[:, col[4]], p[:, col[24]], p[:, col[168]]
    last = last.round(3).sort_values("p_24h", ascending=False)

    output = args.output or args.data_dir / "ban_duration.json"
    records = to_records(last, data_period(coverage))
    write_json(records, output)

    print(f"{len(last):,} IPs | longer ban than today ({TODAY_BAN_H} h) recommended for {(last.ban_h > TODAY_BAN_H).sum():,}")
    print("Recommended ban lengths (hours: IPs):", dict(zip(*np.unique(last.ban_h, return_counts=True))))
    print("\nTop 2:\n" + to_json(records[:2]))
    print(f"\nWritten to {output}")


if __name__ == "__main__":
    main()
