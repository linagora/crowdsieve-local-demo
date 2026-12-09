from __future__ import annotations

import ipaddress
from pathlib import Path

import numpy as np
import pandas as pd

FOLLOWUP_DAYS = 7
LOOKBACK_DAYS = 7
ALLOWED_ORIGINS = {"crowdsec", "llng"}

FEATURES = [
    "alerts_count_7d_before",
    "alert_frequency_per_day_7d",
    "scenario_diversity_7d_before",
    "prior_ban_decisions_before_episode",
    "prior_ban_days_before_episode",
    "episode_decisions_merged",
    "episode_duration_hours",
]


def dates(series):
    return pd.to_datetime(series, utc=True, errors="coerce", format="mixed")


def normalize_ip(value):
    if value is None or pd.isna(value):
        return None
    try:
        return str(ipaddress.ip_address(str(value).strip()))
    except ValueError:
        return None


def duration_hours(value):
    if value is None or pd.isna(value):
        return None
    text = str(value).strip().lower()
    try:
        if text.endswith("h"):
            return float(text[:-1])
        if text.endswith("m"):
            return float(text[:-1]) / 60
        if text.endswith("s"):
            return float(text[:-1]) / 3600
        if text.endswith("d"):
            return float(text[:-1]) * 24
    except ValueError:
        pass
    return None


def load_merged_dataset(merged_db, coverage_csv=None):
    """Construit le dataset depuis merged.db et sa couverture issue de merge_dbs.py."""
    from build_dataset import load_all_databases, make_dataset, read_explicit_coverage

    merged_db = Path(merged_db)
    if not merged_db.is_file():
        raise FileNotFoundError(f"Base SQLite fusionnée introuvable : {merged_db}")

    alerts, decisions, estimated_coverage, _ = load_all_databases([merged_db])
    if coverage_csv is not None:
        coverage_csv = Path(coverage_csv)
        if not coverage_csv.is_file():
            raise FileNotFoundError(f"Fichier de couverture introuvable : {coverage_csv}")
        coverage = read_explicit_coverage(coverage_csv)
    else:
        coverage = estimated_coverage
        print(
            "WARNING: merged_coverage.csv absent ; couverture estimée depuis merged.db. "
            "Les lacunes entre snapshots ne peuvent alors pas être détectées."
        )

    dataset, stats = make_dataset(alerts, decisions, coverage)

    # Harmonise le nom de la feature avec celui attendu par l'inférence et le modèle.
    if "decisions_merged_in_episode" in dataset.columns:
        dataset = dataset.rename(
            columns={"decisions_merged_in_episode": "episode_decisions_merged"}
        )
    return dataset, stats


def _features_for_episode(alerts, decisions, ip, episode_start, expiry_at,
                          decision_count):
    start = pd.Timestamp(episode_start)
    end = pd.Timestamp(expiry_at)
    if start.tzinfo is None:
        start = start.tz_localize("UTC")
    else:
        start = start.tz_convert("UTC")
    if end.tzinfo is None:
        end = end.tz_localize("UTC")
    else:
        end = end.tz_convert("UTC")

    lookback_start = start - pd.Timedelta(days=LOOKBACK_DAYS)
    before = alerts[
        (alerts["ip"] == ip) & (alerts["event_at"] < start)
        & (alerts["event_at"] >= lookback_start)
    ] if not alerts.empty else pd.DataFrame()

    prior = decisions[
        (decisions["ip"] == ip) & (decisions["decision_at"] < start)
    ] if not decisions.empty else pd.DataFrame()

    return {
        "alerts_count_7d_before": int(len(before)),
        "alert_frequency_per_day_7d": float(len(before) / LOOKBACK_DAYS),
        "scenario_diversity_7d_before": (
            int(before["scenario"].nunique()) if not before.empty else 0
        ),
        "prior_ban_decisions_before_episode": int(len(prior)),
        "prior_ban_days_before_episode": (
            int(prior["decision_at"].dt.floor("D").nunique()) if not prior.empty else 0
        ),
        "episode_decisions_merged": int(decision_count),
        "episode_duration_hours": float((end - start).total_seconds() / 3600),
        "data_from": lookback_start.isoformat(),
        "data_to": start.isoformat(),
    }


def create_dataset(alerts=None, decisions=None, coverage=None):
    """Ancienne API conservée pour compatibilité ; préférer load_merged_dataset()."""
    raise NotImplementedError(
        "create_dataset(alerts, decisions) n'est plus utilisé. "
        "Appelez load_merged_dataset(merged_db, coverage_csv)."
    )


def build_inference_features(record):
    """Construit les 7 features depuis un épisode + son historique JSON."""
    ip = normalize_ip(record.get("ip"))
    if not ip:
        raise ValueError("Chaque entrée doit contenir une adresse IP valide.")

    episode_start = pd.to_datetime(record.get("episode_start"), utc=True, errors="raise")
    expiry_at = pd.to_datetime(record.get("expiry_at"), utc=True, errors="raise")
    history = record.get("history") or {}

    alert_rows = []
    for item in history.get("alerts", []):
        scope = str(item.get("source_scope", "ip")).lower()
        if scope != "ip":
            continue
        item_ip = normalize_ip(item.get("source_ip") or item.get("ip") or ip)
        alert_rows.append({
            "ip": item_ip,
            "event_at": pd.to_datetime(
                item.get("start_at") or item.get("event_at"), utc=True, errors="coerce"
            ),
            "scenario": item.get("scenario"),
        })
    alerts = pd.DataFrame(alert_rows, columns=["ip", "event_at", "scenario"])
    if not alerts.empty:
        alerts = alerts[alerts["event_at"].notna()]

    decision_rows = []
    for item in history.get("decisions", []):
        # Même cohorte que pendant l'entraînement : bans IP de 4h,
        # non simulés, émis par CrowdSec ou LLNG.
        if str(item.get("type", "ban")).lower() != "ban":
            continue
        if str(item.get("scope", "ip")).lower() != "ip":
            continue
        if int(item.get("simulated", 0) or 0) != 0:
            continue
        if str(item.get("origin", "crowdsec")).lower() not in ALLOWED_ORIGINS:
            continue
        duration = duration_hours(item.get("duration", "4h"))
        if duration != 4:
            continue
        item_ip = normalize_ip(item.get("value") or item.get("ip") or ip)
        decision_rows.append({
            "ip": item_ip,
            "decision_at": pd.to_datetime(
                item.get("created_at") or item.get("decision_at"),
                utc=True, errors="coerce"
            ),
        })
    decisions = pd.DataFrame(decision_rows, columns=["ip", "decision_at"])
    if not decisions.empty:
        decisions = decisions[decisions["decision_at"].notna()]

    count = int(record.get("episode_decisions_merged", 1))
    features = _features_for_episode(
        alerts, decisions, ip, episode_start, expiry_at, count
    )
    return {name: features[name] for name in FEATURES}, {
        "from": features["data_from"],
        "to": features["data_to"],
    }, ip, episode_start
