"""Train time model 2: dataset -> fit -> evaluate -> save the model file.

1. Honest test: train on every coverage period but the last, test on the last one (data never seen).
2. Final model: refit on all the data, save it with its ban-hour price and the test metrics.

Usage (from the repository root):
    python -m nodes.MLmodels.timeModels.survival.train
"""

import argparse
import json
from pathlib import Path

from ..common.preprocessing import load_alerts, load_coverage
from .ban_policy import tune_lambda
from .config import AVG_BAN_H, BAN_OPTIONS_H, DATA_DIR, MODEL_FILE, TAU_S
from .dataset import training_rows, visits
from .evaluate import evaluate
from .model import fit, prob_back_by, save


def fit_with_policy(v):
    """Forest + price of a ban hour tuned on its banned visits."""
    rsf = fit(v)
    banned = v[v.banned == 1]
    return rsf, tune_lambda(prob_back_by(rsf, banned, BAN_OPTIONS_H), banned, AVG_BAN_H)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR, help="folder with merged.db")
    args = parser.parse_args()

    coverage = load_coverage(args.data_dir / "merged_coverage.csv")
    if len(coverage) < 2:
        raise SystemExit("Need at least 2 coverage periods: one to train on, one to test on")
    v = training_rows(visits(load_alerts(args.data_dir / "merged.db"), coverage, TAU_S))
    last = len(coverage) - 1
    train, test = v[v.period < last], v[v.period == last]
    print(f"{len(v):,} visits of {v.ip.nunique():,} IPs | train {len(train):,} | test {len(test):,}")

    rsf, lam = fit_with_policy(train)
    metrics = evaluate(rsf, lam, train, test)
    print(json.dumps(metrics, indent=2))

    rsf, lam = fit_with_policy(v)
    path = args.data_dir / MODEL_FILE
    save({"rsf": rsf, "lam": lam, "metrics": metrics}, path)
    print(f"Model trained on all {len(v):,} visits, saved to {path}")


if __name__ == "__main__":
    main()
