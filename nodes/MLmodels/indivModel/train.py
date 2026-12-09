"""Entraîne CrowdSieve depuis la base fusionnée produite par merge_dbs.py."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier
from sklearn.metrics import (
    average_precision_score, brier_score_loss, confusion_matrix,
    f1_score, precision_score, recall_score, roc_auc_score,
)
from sklearn.model_selection import GroupShuffleSplit

from preprocessing import FEATURES, load_merged_dataset


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default="../../data",
                        help="Dossier contenant merged.db et merged_coverage.csv")
    parser.add_argument("--merged-db", default=None,
                        help="Chemin explicite vers merged.db (prioritaire sur --data-dir)")
    parser.add_argument("--coverage-csv", default=None,
                        help="CSV de couverture produit par merge_dbs.py")
    parser.add_argument("--outdir", default="crowdsieve_model")
    parser.add_argument("--test-size", type=float, default=0.25)
    parser.add_argument("--threshold", type=float, default=0.5)
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    merged_db = Path(args.merged_db) if args.merged_db else data_dir / "merged.db"
    coverage_csv = (
        Path(args.coverage_csv) if args.coverage_csv
        else merged_db.parent / "merged_coverage.csv"
    )
    if not coverage_csv.is_file():
        coverage_csv = None

    dataset, stats = load_merged_dataset(merged_db, coverage_csv)
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    dataset.to_csv(outdir / "dataset.csv", index=False)

    if dataset.empty:
        raise RuntimeError("Aucun épisode éligible : dataset.csv a été exporté.")
    missing_features = set(FEATURES) - set(dataset.columns)
    if missing_features:
        raise ValueError(f"Features absentes du dataset : {sorted(missing_features)}")
    if "label_reappeared" not in dataset.columns or "ip" not in dataset.columns:
        raise ValueError("Le dataset doit contenir les colonnes ip et label_reappeared.")
    if dataset["label_reappeared"].nunique() < 2:
        raise RuntimeError("Une seule classe dans le dataset : entraînement impossible.")
    if dataset["ip"].nunique() < 4:
        raise RuntimeError("Moins de 4 IP distinctes : split train/test non fiable.")

    X = dataset[FEATURES].replace([np.inf, -np.inf], np.nan).fillna(0)
    y = dataset["label_reappeared"].astype(int)
    groups = dataset["ip"]
    splitter = GroupShuffleSplit(
        n_splits=1, test_size=args.test_size, random_state=42
    )
    train_idx, test_idx = next(splitter.split(X, y, groups=groups))
    X_train, X_test = X.iloc[train_idx], X.iloc[test_idx]
    y_train, y_test = y.iloc[train_idx], y.iloc[test_idx]
    if y_train.nunique() < 2 or y_test.nunique() < 2:
        raise RuntimeError(
            "Le split par IP ne contient pas les deux classes dans train et test."
        )

    model = LGBMClassifier(
        objective="binary", n_estimators=300, learning_rate=0.04,
        num_leaves=15, max_depth=-1, min_child_samples=20,
        subsample=0.9, colsample_bytree=0.9, reg_lambda=1.0,
        class_weight="balanced", random_state=42, verbosity=-1,
    )
    model.fit(X_train, y_train)

    probabilities = model.predict_proba(X_test)[:, 1]
    predictions = (probabilities >= args.threshold).astype(int)
    metrics = {
        **stats,
        "n_train": int(len(train_idx)),
        "n_test": int(len(test_idx)),
        "n_train_ips": int(groups.iloc[train_idx].nunique()),
        "n_test_ips": int(groups.iloc[test_idx].nunique()),
        "threshold": args.threshold,
        "roc_auc": float(roc_auc_score(y_test, probabilities)),
        "average_precision": float(average_precision_score(y_test, probabilities)),
        "precision": float(precision_score(y_test, predictions, zero_division=0)),
        "recall": float(recall_score(y_test, predictions, zero_division=0)),
        "f1": float(f1_score(y_test, predictions, zero_division=0)),
        "brier_score": float(brier_score_loss(y_test, probabilities)),
        "confusion_matrix_labels_0_1": confusion_matrix(
            y_test, predictions, labels=[0, 1]
        ).tolist(),
        "features": FEATURES,
        "merged_db": str(merged_db),
        "coverage_csv": str(coverage_csv) if coverage_csv else None,
        "caveat": "Évaluation exploratoire sur un seul split par IP.",
    }
    joblib.dump(model, outdir / "model.joblib")
    (outdir / "metadata.json").write_text(
        json.dumps({"features": FEATURES, "threshold": args.threshold}, indent=2),
        encoding="utf-8",
    )
    (outdir / "metrics.json").write_text(
        json.dumps(metrics, indent=2), encoding="utf-8"
    )
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
