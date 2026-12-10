"""Run the indiv model (LightGBM, reappearance after a ban) on a database: one JSON object per IP.

It gives this model the same entry point as the other models, run(db_path, since, until, days) -> list of dicts
The features, score, SHAP and summary are those of preprocessing.py and LightGBM.py; only the
input differs: the ban episodes are read from the database instead of a JSON file.

Needs a trained model: run indivModel/train.py first (its --outdir is --model-dir here).

Usage (from the repository root, venv activated):
    python nodes/MLmodels/indivModel/run_indiv.py
    python nodes/MLmodels/indivModel/run_indiv.py --days 30 --model-dir data/ml/indiv_model
"""

import argparse
import json
import sys
import time
from pathlib import Path

import joblib
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
# Trained model: train.py --outdir data/ml/indiv_model (under data/: its dataset.csv holds real IPs)
DEFAULT_MODEL_DIR = ROOT / "data" / "ml" / "indiv_model"


def indiv_modules():
    """The indivModel modules (preprocessing, LightGBM) and build_dataset.

    These files import each other by bare name (`from preprocessing import ...`, `from build_dataset
    import ...`), as scripts run from this folder. Put this folder first on sys.path so that those
    names resolve here, without changing the files.
    """
    for path in (HERE.parent, HERE):  # HERE ends up first: its preprocessing.py is the one imported
        if str(path) in sys.path:
            sys.path.remove(str(path))
        sys.path.insert(0, str(path))
    loaded = sys.modules.get("preprocessing")
    if loaded is not None and Path(getattr(loaded, "__file__", "")).resolve() != HERE / "preprocessing.py":
        raise ImportError("Another module named `preprocessing` is already imported: "
                          "the indivModel files cannot import theirs")
    import build_dataset
    import LightGBM
    import preprocessing
    return preprocessing, LightGBM, build_dataset


def run(db_path, since: str | None = None, until: str | None = None, days: float | None = None,
        model_dir=DEFAULT_MODEL_DIR, threshold: float | None = None) -> list[dict]:
    """One dict per IP with a ban episode starting in the time range, in the shared format.

    Time range: episodes with since <= start < until, then only those of the last `days` days before
    the last alert (no now()). Data from after `until` is never read; the features only use data from
    before each episode anyway.
    """
    preprocessing, lgbm, build_dataset = indiv_modules()
    model_dir = Path(model_dir)
    if not (model_dir / "model.joblib").exists(): # Alert: no model
        raise FileNotFoundError(f"No trained model in {model_dir}: run indivModel/train.py first")
    model = joblib.load(model_dir / "model.joblib")
    metadata = json.loads((model_dir / "metadata.json").read_text(encoding="utf-8"))
    threshold = metadata["threshold"] if threshold is None else threshold
    features_list = preprocessing.FEATURES

    # Load the alerts and decisions from the database.
    # Using the same build_dataset.load_all_databases() as indivModel/train.py
    alerts, decisions, _, _ = build_dataset.load_all_databases([Path(db_path)])
    
    # Filter the alerts and decisions to the time range
    if until:
        end = pd.Timestamp(until)
        end = end.tz_localize("UTC") if end.tzinfo is None else end.tz_convert("UTC")
        alerts = alerts[alerts.event_at < end]
        decisions = decisions[decisions.decision_at < end]
    episodes = build_dataset.build_episodes(decisions)
    if episodes.empty or alerts.empty:
        return []
    if since:
        start = pd.Timestamp(since)
        start = start.tz_localize("UTC") if start.tzinfo is None else start.tz_convert("UTC")
        episodes = episodes[episodes.episode_start >= start]
    if days:
        episodes = episodes[episodes.episode_start >= alerts.event_at.max() - pd.Timedelta(days=float(days))]
    latest = episodes.sort_values("episode_start").groupby("ip").tail(1)
    if latest.empty:
        return []

    # Same features as LightGBM.py (preprocessing.build_inference_features -> _features_for_episode).
    # Each IP's own alerts and decisions are passed: the function keeps only that IP's rows anyway.
    alerts_by_ip = dict(tuple(alerts.groupby("ip")))
    decisions_by_ip = dict(tuple(decisions.groupby("ip")))
    no_alerts, no_decisions = alerts.iloc[0:0], decisions.iloc[0:0]
    rows = []
    for ep in latest.itertuples(index=False):
        f = preprocessing._features_for_episode(
            alerts_by_ip.get(ep.ip, no_alerts), decisions_by_ip.get(ep.ip, no_decisions),
            ep.ip, ep.episode_start, ep.expiry_at, ep.decision_count)
        rows.append((ep.ip, f))
    X = pd.DataFrame([[f[name] for name in features_list] for _, f in rows], columns=features_list)
    scores = model.predict_proba(X)[:, 1]

    # Same fields as the output of LightGBM.py main(), except data_period written with "Z" (UTC) as
    # the other models do
    def utc(value):
        return pd.Timestamp(value).tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ")

    outputs = []
    for i, (ip, f) in enumerate(rows):
        score = float(scores[i])
        x = X.iloc[[i]]
        shap_rows = lgbm.shap_explanation(model, x)
        outputs.append({
            "ip": ip,
            "model": lgbm.MODEL_NAME,
            "flag": bool(score >= threshold),
            "summary": lgbm.explain_in_english(score, shap_rows),
            "data_period": {"from": utc(f["data_from"]), "to": utc(f["data_to"])},
            "evidence": {
                "score": score,
                "threshold": float(threshold),
                "prediction_target": "IP reappears within 7 days after ban expiry",
                "features": {name: f[name] for name in features_list},
                "shap": sorted(shap_rows, key=lambda r: abs(r["contribution"]), reverse=True),
            },
        })
    return outputs


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "merged.db", help="source SQLite database")
    parser.add_argument("--since", help="only episodes starting at or after this time (ISO, UTC)")
    parser.add_argument("--until", help="only use data before this time (ISO, UTC)")
    parser.add_argument("--days", type=float, help="only episodes of the last N days before the last alert")
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL_DIR, help="output folder of train.py")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "ml" / "indiv", help="output folder")
    args = parser.parse_args()
    if not args.db.exists():
        raise SystemExit(f"Database not found: {args.db}")

    t0 = time.perf_counter()
    outputs = run(args.db, args.since, args.until, args.days, args.model_dir)
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / "indiv_output.json"
    path.write_text(json.dumps(outputs, ensure_ascii=False, indent=1, allow_nan=False), encoding="utf-8")
    # Counts only
    print(f"IPs checked: {len(outputs)}, flagged: {sum(o['flag'] for o in outputs)} "
          f"({time.perf_counter() - t0:.1f} s)")
    print(f"Written to {path}")


if __name__ == "__main__":
    main()
