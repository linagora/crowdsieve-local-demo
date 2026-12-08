#!/usr/bin/env python3
"""
CrowdSieve — construction automatique du dataset de réapparition après bannissement.

Entrée par défaut :
  <data-dir>/merged.db et <data-dir>/merged_coverage.csv, produits par merge_dbs.py
  (data-dir par défaut : ../../data)
  (fusion de tous les snapshots, doublons supprimés par id)

Sorties :
  crowdsieve_dataset.csv
  crowdsieve_dataset_report.txt

Les bases sont fusionnées avant la reconstruction des épisodes. Les doublons
strictement identiques entre snapshots sont supprimés. Les épisodes peuvent
donc commencer dans une base et se terminer dans une autre.

ATTENTION À LA COUVERTURE :
Les fenêtres de couverture sont estimées, pour chaque base, par le minimum et
le maximum des dates d'événements (alerts.start_at et decisions.created_at),
puis réunies lorsqu'elles se chevauchent. C'est une approximation : si les
bornes réelles de collecte sont connues, il est préférable de les fournir
explicitement avec --coverage-csv (colonnes db,start,end, dates ISO-8601 UTC).

Dépendances : pandas
"""

import argparse
import ipaddress
import sqlite3
from pathlib import Path

import pandas as pd


FOLLOWUP_DAYS = 7
FEATURE_LOOKBACK_DAYS = 7
ALLOWED_ORIGINS = {"crowdsec", "llng"}


def read_table(db_path, table):
    with sqlite3.connect(str(db_path)) as conn:
        return pd.read_sql_query(f'SELECT * FROM "{table}"', conn)


def parse_dates(series):
    return pd.to_datetime(series, utc=True, errors="coerce", format="mixed")


def normalize_ip(value):
    if value is None or pd.isna(value):
        return None
    try:
        return str(ipaddress.ip_address(str(value).strip()))
    except ValueError:
        return None


def duration_to_hours(value):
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


def table_fingerprint_deduplicate(df):
    """Supprime les lignes strictement identiques, quel que soit leur fichier source."""
    if df.empty:
        return df
    # Les listes/dictionnaires éventuels sont convertis en représentation stable.
    normalized = df.astype("string").fillna("<NA>")
    fingerprints = pd.util.hash_pandas_object(normalized, index=False)
    return df.loc[~fingerprints.duplicated()].copy()


def estimate_db_coverage(alerts_raw, decisions_raw):
    dates = []
    if "start_at" in alerts_raw:
        dates.extend(parse_dates(alerts_raw["start_at"]).dropna().tolist())
    if "created_at" in decisions_raw:
        dates.extend(parse_dates(decisions_raw["created_at"]).dropna().tolist())
    if not dates:
        return None
    return (min(dates), max(dates))


def merge_intervals(intervals):
    """Réunit les fenêtres de collecte qui se chevauchent ou se touchent."""
    if not intervals:
        return []
    intervals = sorted(intervals, key=lambda x: x[0])
    merged = [list(intervals[0])]
    for start, end in intervals[1:]:
        if start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def load_all_databases(db_paths):
    alerts_frames = []
    decisions_frames = []
    coverage = []
    per_db = []

    for db_path in db_paths:
        alerts_raw = read_table(db_path, "alerts")
        decisions_raw = read_table(db_path, "decisions")

        window = estimate_db_coverage(alerts_raw, decisions_raw)
        if window:
            coverage.append(window)

        # Alertes : source_ip en priorité, source_value en secours.
        fallback = (
            alerts_raw["source_ip"].isna()
            | alerts_raw["source_ip"].astype(str).str.strip().eq("")
        )
        alerts_raw["ip_raw"] = alerts_raw["source_ip"]
        alerts_raw.loc[fallback, "ip_raw"] = alerts_raw.loc[fallback, "source_value"]
        alerts_raw["ip"] = alerts_raw["ip_raw"].map(normalize_ip)
        alerts_raw["event_at"] = parse_dates(alerts_raw["start_at"])
        alerts_raw["scope_norm"] = alerts_raw["source_scope"].astype(str).str.lower()
        alerts = alerts_raw[
            alerts_raw["ip"].notna()
            & alerts_raw["event_at"].notna()
            & alerts_raw["scope_norm"].eq("ip")
        ].copy()
        alerts["source_db"] = db_path.name

        # Décisions de référence.
        decisions_raw["ip"] = decisions_raw["value"].map(normalize_ip)
        decisions_raw["decision_at"] = parse_dates(decisions_raw["created_at"])
        decisions_raw["duration_hours"] = decisions_raw["duration"].map(duration_to_hours)
        decisions_raw["expiry_at"] = decisions_raw["decision_at"] + pd.to_timedelta(
            decisions_raw["duration_hours"], unit="h"
        )
        decisions_raw["scope_norm"] = decisions_raw["scope"].astype(str).str.lower()
        decisions_raw["origin_norm"] = decisions_raw["origin"].astype(str).str.lower()
        decisions_raw["type_norm"] = decisions_raw["type"].astype(str).str.lower()

        decisions = decisions_raw[
            decisions_raw["ip"].notna()
            & decisions_raw["decision_at"].notna()
            & decisions_raw["expiry_at"].notna()
            & decisions_raw["scope_norm"].eq("ip")
            & decisions_raw["type_norm"].eq("ban")
            & decisions_raw["simulated"].fillna(0).astype(int).eq(0)
            & decisions_raw["origin_norm"].isin(ALLOWED_ORIGINS)
            & decisions_raw["duration_hours"].eq(4)
        ].copy()
        decisions["source_db"] = db_path.name

        alerts_frames.append(alerts)
        decisions_frames.append(decisions)
        per_db.append({
            "db": db_path.name,
            "alerts_valid": len(alerts),
            "decisions_valid": len(decisions),
            "coverage": window,
        })

    alerts = pd.concat(alerts_frames, ignore_index=True) if alerts_frames else pd.DataFrame()
    decisions = (
        pd.concat(decisions_frames, ignore_index=True)
        if decisions_frames else pd.DataFrame()
    )

    # Déduplication inter-bases : toutes les colonnes d'origine sont conservées,
    # sauf source_db qui diffère nécessairement entre deux snapshots.
    def deduplicate_preserving_source(frame):
        if frame.empty:
            return frame
        compare = frame.drop(columns=["source_db"], errors="ignore")
        normalized = compare.astype("string").fillna("<NA>")
        fingerprints = pd.util.hash_pandas_object(normalized, index=False)
        return frame.loc[~fingerprints.duplicated()].copy()

    alerts = deduplicate_preserving_source(alerts)
    decisions = deduplicate_preserving_source(decisions)

    return alerts, decisions, merge_intervals(coverage), per_db


def build_episodes(decisions):
    """Fusionne les intervalles qui se chevauchent pour chaque IP, tous fichiers confondus."""
    episodes = []
    if decisions.empty:
        return pd.DataFrame()

    for ip, group in decisions.sort_values("decision_at").groupby("ip", sort=False):
        current = None
        for row in group.itertuples(index=False):
            start, expiry = row.decision_at, row.expiry_at
            if current is None or start > current["expiry_at"]:
                if current is not None:
                    episodes.append(current)
                current = {
                    "ip": ip,
                    "episode_start": start,
                    "expiry_at": expiry,
                    "decision_count": 1,
                    "trigger_alert_ids": [getattr(row, "alert_id", None)],
                    "origins": {row.origin_norm},
                    "source_dbs": {row.source_db},
                }
            else:
                current["expiry_at"] = max(current["expiry_at"], expiry)
                current["decision_count"] += 1
                current["trigger_alert_ids"].append(getattr(row, "alert_id", None))
                current["origins"].add(row.origin_norm)
                current["source_dbs"].add(row.source_db)

        if current is not None:
            episodes.append(current)

    out = pd.DataFrame(episodes)
    if out.empty:
        return out
    out["trigger_alert_ids"] = out["trigger_alert_ids"].map(
        lambda values: ",".join(str(v) for v in values if pd.notna(v))
    )
    out["decision_origins"] = out["origins"].map(lambda values: ",".join(sorted(values)))
    out["source_databases"] = out["source_dbs"].map(
        lambda values: ",".join(sorted(values))
    )
    return out.drop(columns=["origins", "source_dbs"])


def find_complete_coverage(expiry_at, followup_end, coverage):
    """Retourne la fenêtre de collecte qui couvre intégralement le suivi."""
    for start, end in coverage:
        if expiry_at >= start and followup_end <= end:
            return start, end
    return None


def make_dataset(alerts, decisions, coverage):
    episodes = build_episodes(decisions)
    if episodes.empty:
        return pd.DataFrame(), {
            "episodes_built": 0, "episodes_included": 0,
            "excluded_incomplete_followup": 0, "positive": 0, "negative": 0,
        }

    alert_groups = {
        ip: group.sort_values("event_at")
        for ip, group in alerts.groupby("ip", sort=False)
    } if not alerts.empty else {}
    decision_groups = {
        ip: group.sort_values("decision_at")
        for ip, group in decisions.groupby("ip", sort=False)
    }

    lookback = pd.Timedelta(days=FEATURE_LOOKBACK_DAYS)
    followup = pd.Timedelta(days=FOLLOWUP_DAYS)
    rows = []
    excluded = 0

    for ep in episodes.itertuples(index=False):
        followup_end = ep.expiry_at + followup
        covered_window = find_complete_coverage(ep.expiry_at, followup_end, coverage)
        if covered_window is None:
            excluded += 1
            continue
        coverage_start, _ = covered_window

        ip_alerts = alert_groups.get(ep.ip, pd.DataFrame())
        if ip_alerts.empty:
            before_alerts = after_alerts = ip_alerts
        else:
            before_alerts = ip_alerts[
                (ip_alerts["event_at"] < ep.episode_start)
                & (ip_alerts["event_at"] >= max(coverage_start, ep.episode_start - lookback))
            ]
            after_alerts = ip_alerts[
                (ip_alerts["event_at"] > ep.expiry_at)
                & (ip_alerts["event_at"] <= followup_end)
            ]

        ip_decisions = decision_groups.get(ep.ip, pd.DataFrame())
        prior_decisions = (
            ip_decisions[ip_decisions["decision_at"] < ep.episode_start]
            if not ip_decisions.empty else ip_decisions
        )

        rows.append({
            "ip": ep.ip,
            "episode_start": ep.episode_start.isoformat(),
            "expiry_at": ep.expiry_at.isoformat(),
            "followup_end": followup_end.isoformat(),
            "label_reappeared": int(not after_alerts.empty),
            "alerts_count_7d_before": int(len(before_alerts)),
            "alert_frequency_per_day_7d": round(
                len(before_alerts) / FEATURE_LOOKBACK_DAYS, 6
            ),
            "scenario_diversity_7d_before": (
                int(before_alerts["scenario"].nunique())
                if not before_alerts.empty and "scenario" in before_alerts else 0
            ),
            "prior_ban_decisions_before_episode": int(len(prior_decisions)),
            "prior_ban_days_before_episode": (
                int(prior_decisions["decision_at"].dt.floor("D").nunique())
                if not prior_decisions.empty else 0
            ),
            "decisions_merged_in_episode": int(ep.decision_count),
            "episode_duration_hours": round(
                (ep.expiry_at - ep.episode_start).total_seconds() / 3600, 4
            ),
            "trigger_alert_ids": ep.trigger_alert_ids,
            "decision_origins": ep.decision_origins,
            "source_databases": ep.source_databases,
        })

    dataset = pd.DataFrame(rows)
    stats = {
        "episodes_built": int(len(episodes)),
        "episodes_included": int(len(dataset)),
        "excluded_incomplete_followup": int(excluded),
        "positive": int(dataset["label_reappeared"].sum()) if not dataset.empty else 0,
        "negative": int((dataset["label_reappeared"] == 0).sum()) if not dataset.empty else 0,
    }
    return dataset, stats


def read_explicit_coverage(path):
    frame = pd.read_csv(path)
    required = {"db", "start", "end"}
    if not required.issubset(frame.columns):
        raise ValueError("--coverage-csv doit contenir les colonnes db,start,end")
    intervals = []
    for row in frame.itertuples(index=False):
        start, end = pd.to_datetime(row.start, utc=True), pd.to_datetime(row.end, utc=True)
        if end < start:
            raise ValueError(f"Fenêtre de couverture invalide pour {row.db}")
        intervals.append((start, end))
    return merge_intervals(intervals)


def main():
    parser = argparse.ArgumentParser(
        description="Construit le dataset à partir de toutes les bases SQLite d'un dossier."
    )
    parser.add_argument("--data-dir", default="../../data", help="Dossier contenant les .db")
    parser.add_argument("--pattern", default="merged.db", help="Motif des bases (merged.db produite par merge_dbs.py)")
    parser.add_argument("--output", default=None)
    parser.add_argument("--report", default=None)
    parser.add_argument(
        "--coverage-csv", default=None,
        help="CSV optionnel avec db,start,end pour les vraies fenêtres de collecte "
             "(défaut : <data-dir>/merged_coverage.csv, produit par merge_dbs.py)",
    )
    args = parser.parse_args()
    data_dir = Path(args.data_dir).resolve()
    output_path = Path(args.output) if args.output else data_dir / "crowdsieve_dataset.csv"
    report_path = Path(args.report) if args.report else data_dir / "crowdsieve_dataset_report.txt"

    # Fichier donné explicitement mais absent : probablement une faute de frappe, on s'arrête.
    # Fichier par défaut absent : on estime la couverture à partir des bases, avec un avertissement.
    if args.coverage_csv:
        coverage_csv = Path(args.coverage_csv)
        if not coverage_csv.exists():
            raise FileNotFoundError(f"Fichier de couverture introuvable : {coverage_csv}")
    else:
        coverage_csv = data_dir / "merged_coverage.csv"
        if not coverage_csv.exists():
            # ASCII only: the Windows console (cp932) cannot print accented letters
            print(f"WARNING: {coverage_csv} not found, coverage estimated from the databases "
                  "(wrong for merged.db: gaps between snapshots are lost)")
            coverage_csv = None

    db_paths = sorted(p for p in data_dir.glob(args.pattern) if p.is_file())
    if not db_paths:
        raise FileNotFoundError(f"Aucune base correspondant à {args.pattern!r} dans {data_dir}")

    for db in db_paths:
        # Vérification rapide de la présence des tables attendues.
        with sqlite3.connect(str(db)) as conn:
            tables = {
                row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        missing = {"alerts", "decisions"} - tables
        if missing:
            raise ValueError(f"{db}: tables manquantes : {', '.join(sorted(missing))}")

    alerts, decisions, estimated_coverage, per_db = load_all_databases(db_paths)
    coverage = (
        read_explicit_coverage(coverage_csv)
        if coverage_csv else estimated_coverage
    )

    dataset, stats = make_dataset(alerts, decisions, coverage)
    dataset.to_csv(output_path, index=False)

    report = [
        "CROWDSIEVE — RAPPORT DE CONSTRUCTION DU DATASET",
        "",
        f"Bases analysées : {len(db_paths)}",
        *[f"  - {x['db']} : {x['alerts_valid']} alertes valides, "
          f"{x['decisions_valid']} décisions valides" for x in per_db],
        f"Fenêtres de couverture retenues : {len(coverage)}",
        f"Alertes IP valides après déduplication : {len(alerts)}",
        f"Décisions retenues après déduplication : {len(decisions)}",
        f"Épisodes reconstruits : {stats['episodes_built']}",
        f"Épisodes inclus : {stats['episodes_included']}",
        f"Épisodes exclus faute de suivi complet : {stats['excluded_incomplete_followup']}",
        f"Label 1 — alerte après expiration : {stats['positive']}",
        f"Label 0 — aucun signal durant 7 jours complets : {stats['negative']}",
        "",
        "RÈGLES APPLIQUÉES",
        "- Les snapshots sont fusionnés par merge_dbs.py (doublons supprimés par id).",
        "- Les lignes strictement identiques entre snapshots sont dédupliquées.",
        "- Les épisodes d'une même IP sont fusionnés si les bannissements se chevauchent.",
        "- Les décisions CrowdSieve sont exclues ; origines retenues : CrowdSec et LLNG.",
        "- Décisions : ban IP, non simulées, durée exactement 4h.",
        "- Alertes datées avec start_at ; received_at n'est pas utilisé.",
        "- Les features sont calculées avant le début de l'épisode.",
        "- Label 1 : alerte après expiration et dans les 7 jours suivants.",
        "- Label 0 : suivi complet de 7 jours sans alerte.",
        "- Les épisodes dont le suivi traverse une lacune de couverture sont exclus.",
        "",
        "ATTENTION — COUVERTURE",
        (
            "Fenêtres explicites fournies par --coverage-csv."
            if coverage_csv else
            "Fenêtres estimées avec les dates min/max présentes dans chaque base. "
            "Cette approximation ne remplace pas les bornes réelles de collecte."
        ),
        "Les alertes réapparues sont un proxy de récurrence détectée, pas une preuve de malveillance.",
        "Les variables et labels ne démontrent pas un effet causal d'une durée de bannissement.",
        "",
        f"CSV : {output_path}",
        f"Rapport : {report_path}",
    ]
    report_path.write_text("\n".join(report), encoding="utf-8")
    print("\n".join(report))


if __name__ == "__main__":
    main()
