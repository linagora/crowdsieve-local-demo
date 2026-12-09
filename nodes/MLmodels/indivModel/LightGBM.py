from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from preprocessing import FEATURES, build_inference_features

MODEL_NAME = "post_ban_reappearance"
FEATURE_EXPLANATIONS = {
    "alerts_count_7d_before": "the number of alerts in the 7 days before the ban episode",
    "alert_frequency_per_day_7d": "the average daily alert frequency before the ban episode",
    "scenario_diversity_7d_before": "the diversity of alert scenarios before the ban episode",
    "prior_ban_decisions_before_episode": "the number of earlier ban decisions",
    "prior_ban_days_before_episode": "the number of distinct days with an earlier ban",
    "episode_decisions_merged": "the number of ban decisions merged into this episode",
    "episode_duration_hours": "the duration of the ban episode in hours",
}


def shap_explanation(model, x):
    """Retourne contributions SHAP locales; fallback lisible si SHAP indisponible."""
    try:
        import shap
        explainer = shap.TreeExplainer(model)
        values = explainer.shap_values(x)
        if isinstance(values, list):
            values = values[1] if len(values) > 1 else values[0]
        arr = np.asarray(values)
        if arr.ndim == 3:
            # Certaines versions de SHAP renvoient [échantillon, feature, classe].
            arr = arr[0, :, 1]
        elif arr.ndim == 2:
            arr = arr[0]
        arr = arr[:len(FEATURES)]
        return [
            {"feature": name, "value": float(x.iloc[0][name]),
             "contribution": float(arr[i])}
            for i, name in enumerate(FEATURES)
        ]
    except Exception:
        # Le score reste disponible même si SHAP ne peut pas être chargé.
        return []


def explain_in_english(score, shap_rows):
    if not shap_rows:
        return (
            f"The model estimates a {score:.1%} probability that this IP will "
            "reappear within 7 days after the ban episode expires."
        )
    ranked = sorted(shap_rows, key=lambda row: abs(row["contribution"]), reverse=True)
    drivers = []
    for row in ranked[:3]:
        direction = "increases" if row["contribution"] > 0 else "decreases"
        drivers.append(
            f"{FEATURE_EXPLANATIONS[row['feature']]} {direction} the prediction"
        )
    return (
        f"The model estimates a {score:.1%} probability that this IP will reappear "
        f"within 7 days after the ban episode expires. Main factors: "
        + "; ".join(drivers) + "."
    )


def load_records(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        return [data]
    if isinstance(data, list):
        return data
    raise ValueError("L'entrée doit être un objet JSON ou une liste d'objets.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True, help="Fichier JSON d'entrée")
    parser.add_argument("--model-dir", default="crowdsieve_model")
    parser.add_argument("--threshold", type=float, default=None)
    args = parser.parse_args()

    model_dir = Path(args.model_dir)
    model = joblib.load(model_dir / "model.joblib")
    metadata = json.loads((model_dir / "metadata.json").read_text(encoding="utf-8"))
    threshold = args.threshold if args.threshold is not None else metadata["threshold"]

    records = load_records(args.input)
    results_by_ip = {}
    for record in records:
        features, period, ip, episode_start = build_inference_features(record)
        x = pd.DataFrame([[features[name] for name in FEATURES]], columns=FEATURES)
        score = float(model.predict_proba(x)[0, 1])
        shap_rows = shap_explanation(model, x)
        output = {
            "ip": ip,
            "model": MODEL_NAME,
            "flag": bool(score >= threshold),
            "summary": explain_in_english(score, shap_rows),
            "data_period": period,
            "evidence": {
                "score": score,
                "threshold": float(threshold),
                "prediction_target": "IP reappears within 7 days after ban expiry",
                "features": features,
                "shap": sorted(
                    shap_rows, key=lambda row: abs(row["contribution"]), reverse=True
                )[:len(FEATURES)],
            },
        }
        # En cas de plusieurs épisodes, on conserve le plus récent.
        previous = results_by_ip.get(ip)
        if previous is None or episode_start.isoformat() >= previous["_episode_start"]:
            output["_episode_start"] = episode_start.isoformat()
            results_by_ip[ip] = output

    outputs = []
    for item in results_by_ip.values():
        item.pop("_episode_start", None)
        outputs.append(item)
    payload = outputs[0] if len(outputs) == 1 else outputs
    print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"LightGBM error: {exc}", file=sys.stderr)
        sys.exit(1)
