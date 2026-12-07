"""Grouping model: /24 and ASN Isolation Forest + username campaign graph, one JSON object per IP.

Main part: finds networks that behave unusually. Features per /24 and per ASN come from
preprocessing_grouping.py (with the ban correction: a ban does not make a network look quiet). An
Isolation Forest is fitted on each level; networks with fewer than MIN_IPS IPs are not scored (one IP is
not a network, and a Range decision only makes sense for several IPs).

Supporting part (evidence only, never changes the flag): a graph of IPs that tried the same rare
usernames (llng/* alerts left out), which finds campaigns spread over different networks, e.g. IPs not
banned yet that use the same wordlist as banned ones. Settings of the validated graph method: a username
counts when 2+ IPs and at most 5% of the IPs with usernames tried it; two IPs are linked when they share
3+ such usernames, each adding 1 / ln(1 + IPs using it) (rare names weigh more); Louvain finds the
campaigns. Usernames themselves are never written out, only counts.

Output: one JSON object per IP of the batch, flagged or not (shared format of the team):
  ip           key used to aggregate the models
  model        "subnet_asn_anomaly"
  flag         true if the IP's /24 is unusual (the ASN is supporting evidence only)
  summary      a few plain-English sentences for the agent, built by rules from the values (no LLM)
  data_period  {"from", "to"}: time range of the data used (UTC)
  evidence     values for code: the /24 and ASN results, the IP's ban information and its
               campaign (null when the IP shares no usernames).
               score = percentile among the scored networks (1 = most unusual; null when the network
               has fewer than MIN_IPS IPs); the /24's flag is the top-level flag;
               real_alerts_since_last_ban only counts received alerts (never carried ones), so that
               the decision step can refuse a new ban based on carried activity alone.

The output contains real IPs: it is written under data/ (not committed). Only counts are printed.

Usage (from the repository root, venv activated):
    python nodes/MLmodels/model_grouping.py --db crowdsieve_10.db
    python nodes/MLmodels/model_grouping.py --db crowdsieve_10.db --until 2026-10-20 --out data/ml/grouping_1020
    python nodes/MLmodels/model_grouping.py --db crowdsieve_10.db --no-asn --no-graph

    from nodes.MLmodels.model_grouping import run
    outputs = run("crowdsieve.db")          # list of dicts, one per IP
"""

import argparse
import json
import math
import sys
from pathlib import Path

import networkx as nx
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

try:  # imported as nodes.MLmodels.model_grouping
    from .preprocessing_grouping import ASN_FEATURES, SUBNET_FEATURES, load
except ImportError:  # run as a script
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from preprocessing_grouping import ASN_FEATURES, SUBNET_FEATURES, load

ROOT = Path(__file__).resolve().parents[2]
MODEL_NAME = "subnet_asn_anomaly"
# Same settings as the validated runs (and as the team's IP-level Isolation Forest)
N_ESTIMATORS = 200
CONTAMINATION = 0.05
SEED = 42
MIN_IPS = 2
# A feature is reported as unusual when it is in the top or bottom 5% of the scored networks
UNUSUAL_PCT = 0.05
MAX_UNUSUAL = 3
# Campaign graph (settings of the validated graph method)
MAX_USERNAME_SHARE = 0.05  # usernames tried by more of the IPs (root, admin...) link everyone: left out
MIN_SHARED = 3             # with 2, loose groups of hundreds of IPs; with 3, dense same-wordlist groups
LOUVAIN_RESOLUTION = 1.0

# Plain-English wording of the features for the summary: (when high, when low)
FEATURE_LABELS = {
    "total_alerts": ("many alerts", "few alerts"),
    "machines": ("many servers attacked", "few servers attacked"),
    "active_days": ("active on many days", "active on few days"),
    "active_ratio": ("active on many days", "active on few days"),
    "n_ips": ("many attacking IPs", "few attacking IPs"),
    "top_ip_share": ("alerts concentrated on one IP", "alerts spread over many IPs"),
    "mean_ip_days": ("IPs active on many days", "IPs active on few days"),
    "max_streak_days": ("long runs of consecutive active days", "short runs of activity"),
    "mean_ip_alerts": ("many alerts per IP", "few alerts per IP"),
    "mean_ip_machines": ("many servers attacked per IP", "few servers attacked per IP"),
    "multi_agent_share": ("most IPs attack several servers", "few IPs attack several servers"),
}


def score_networks(df: pd.DataFrame, features: list[str]) -> pd.DataFrame:
    """Add scored, anomaly, score (percentile, 1 = most unusual) and unusual_features."""
    df = df.copy()
    df["scored"] = df["n_ips"] >= MIN_IPS
    df["anomaly"] = False
    df["score"] = np.nan
    df["unusual_features"] = None
    scored = df[df["scored"]]
    if len(scored) < 2:
        return df
    X = np.log1p(scored[features].to_numpy(dtype=float))
    model = IsolationForest(n_estimators=N_ESTIMATORS, contamination=CONTAMINATION, random_state=SEED).fit(X)
    df.loc[scored.index, "anomaly"] = model.predict(X) == -1
    df.loc[scored.index, "score"] = pd.Series(-model.decision_function(X), index=scored.index).rank(pct=True)

    # Which features make an unusual network stand out (percentile among the scored networks),
    # most extreme first
    pct = scored[features].rank(pct=True)
    for i in df.index[df["anomaly"]]:
        extreme = [(abs(pct.at[i, f] - 0.5), f) for f in features
                   if pct.at[i, f] >= 1 - UNUSUAL_PCT or pct.at[i, f] <= UNUSUAL_PCT]
        df.at[i, "unusual_features"] = [
            {"feature": f, "value": _clean(scored.at[i, f]), "level": "high" if pct.at[i, f] > 0.5 else "low"}
            for _, f in sorted(extreme, reverse=True)[:MAX_UNUSUAL]]
    return df


def campaign_evidence(user_links: pd.DataFrame, banned: set) -> dict:
    """Campaign of each linked IP: {ip: {campaign_id, size, n_banned, n_neighbours, n_banned_neighbours}}."""
    if user_links.empty:
        return {}
    ips_per_name = user_links.groupby("username")["ip"].nunique()
    n_ips_with_names = user_links["ip"].nunique()
    kept = ips_per_name[(ips_per_name >= 2) & (ips_per_name / n_ips_with_names <= MAX_USERNAME_SHARE)]
    links = user_links[user_links["username"].isin(kept.index)].copy()
    if links.empty:
        return {}
    links["w"] = 1 / np.log1p(links["username"].map(kept))  # Adamic-Adar: rare names weigh more
    pairs = links.merge(links[["ip", "username"]], on="username", suffixes=("_a", "_b"))
    pairs = pairs[pairs["ip_a"] < pairs["ip_b"]]
    pairs = pairs.groupby(["ip_a", "ip_b"]).agg(n_shared=("username", "size"), weight=("w", "sum")).reset_index()
    pairs = pairs[pairs["n_shared"] >= MIN_SHARED].sort_values(["ip_a", "ip_b"])
    if pairs.empty:
        return {}

    # Edges in a fixed order: Louvain depends on it, even with a fixed seed
    G = nx.Graph()
    G.add_weighted_edges_from(pairs[["ip_a", "ip_b", "weight"]].itertuples(index=False, name=None))
    communities = nx.community.louvain_communities(G, weight="weight", resolution=LOUVAIN_RESOLUTION, seed=SEED)
    communities = sorted(communities, key=lambda c: (-len(c), min(c)))

    evidence = {}
    for cid, members in enumerate(communities):
        n_banned = sum(ip in banned for ip in members)
        for ip in members:
            neighbours = list(G[ip])
            evidence[ip] = {"campaign_id": cid, "size": len(members), "n_banned": n_banned,
                            "n_neighbours": len(neighbours),
                            "n_banned_neighbours": sum(nb in banned for nb in neighbours)}
    return evidence


def _clean(value):
    """JSON-friendly value: numpy types to Python, NaN to None, timestamps to ISO UTC."""
    if value is None or value is pd.NaT:
        return None
    if isinstance(value, pd.Timestamp):
        return None if pd.isna(value) else value.tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return None if math.isnan(value) else round(float(value), 4)
    return value


def _network_evidence(row: dict, key: str, with_flag: bool) -> dict:
    """Evidence of one network. score is null when the network is not scored (fewer than MIN_IPS IPs).
    The /24 has no flag of its own: it is the top-level flag."""
    ev = {key: _clean(row[key])}
    if with_flag:
        ev["flag"] = bool(row["anomaly"])
    ev.update(score=_clean(row["score"]), n_ips=_clean(row["n_ips"]), n_banned_ips=_clean(row["n_banned_ips"]),
              alerts_seen=_clean(row["total_alerts_seen"]), banned_share=_clean(row["banned_share"]),
              ban_flag=bool(row["ban_flag"]))
    if row["anomaly"]:
        ev["unusual_features"] = row["unusual_features"]
    return ev


def _feature_words(features: list[dict]) -> str:
    words = []
    for f in features:
        high, low = FEATURE_LABELS.get(f["feature"], (f"high {f['feature']}", f"low {f['feature']}"))
        word = high if f["level"] == "high" else low
        if word not in words:  # active_days and active_ratio say the same thing
            words.append(word)
    return ", ".join(words)


def _summary(ip_row: dict, subnet: dict | None, asn: dict | None, campaign: dict | None) -> str:
    """Rule-based text from the values (no LLM). subnet and asn are the internal network rows."""
    if subnet is None:
        text = "No /24 score (not an IPv4 address)."
    elif not subnet["scored"]:
        text = "Only IP of its /24 in the data: no network score."
    elif subnet["anomaly"]:
        top = max(1, round((1 - subnet["score"]) * 100))
        text = (f"Its /24 is unusual (top {top}% of the scored /24s): {subnet['n_ips']} attacking IPs, "
                f"{subnet['n_banned_ips']} banned.")
        if subnet["unusual_features"]:
            text += f" It stands out with {_feature_words(subnet['unusual_features'])}."
    else:
        text = f"Its /24 does not look unusual ({subnet['n_ips']} attacking IPs, {subnet['n_banned_ips']} banned)."
    if subnet is not None and subnet["ban_flag"]:
        text += (f" Bans cover {subnet['banned_share']:.0%} of the /24's IP time, "
                 "so it looks quieter than it is.")
    if asn is not None and asn["anomaly"]:
        text += " Its ASN is also unusual."
    if campaign is not None:
        if campaign["n_banned_neighbours"]:
            text += (f" Tried the same rare usernames as {campaign['n_banned_neighbours']} banned IP(s) "
                     f"(campaign of {campaign['size']} IPs, {campaign['n_banned']} banned).")
        else:
            text += (f" Tried the same rare usernames as {campaign['n_neighbours']} other IP(s) "
                     f"(campaign of {campaign['size']} IPs, {campaign['n_banned']} banned).")
    if ip_row["banned_at_end"]:
        text += " The IP is still banned at the end of the data."
    elif pd.notna(ip_row["last_ban_end"]) and ip_row["real_alerts_since_last_ban"] == 0:
        text += " No new alert from the IP since its last ban ended."
    return text


def run(db_path, until: str | None = None, use_asn: bool = True, use_graph: bool = True) -> list[dict]:
    """Score the /24s (and ASNs), find the campaigns, and return one JSON-ready dict per IP."""
    return _build(db_path, until, use_asn, use_graph)[0]


def _build(db_path, until, use_asn, use_graph) -> tuple[list[dict], dict]:
    """The per-IP outputs, and counts for the command line (computed on the internal tables)."""
    data = load(db_path, until)
    subnets = score_networks(data.subnets, SUBNET_FEATURES)
    asns = score_networks(data.asns, ASN_FEATURES) if use_asn else None
    banned = set(data.ips.loc[data.ips["banned"], "ip"])
    campaigns = campaign_evidence(data.user_links, banned) if use_graph else {}
    period = {"from": _clean(pd.Timestamp(data.period_start)), "to": _clean(pd.Timestamp(data.period_end))}

    subnet_rows = {r["subnet"]: r for r in subnets.to_dict("records")}
    asn_rows = {r["asn"]: r for r in asns.to_dict("records")} if use_asn else {}
    subnet_ev = {k: _network_evidence(r, "subnet", with_flag=False) for k, r in subnet_rows.items()}
    asn_ev = {k: _network_evidence(r, "asn", with_flag=True) for k, r in asn_rows.items()}

    outputs = []
    for row in data.ips.to_dict("records"):
        subnet = subnet_rows.get(row["subnet"]) if pd.notna(row["subnet"]) else None
        asn = asn_rows.get(row["asn"]) if use_asn and pd.notna(row["asn"]) else None
        campaign = campaigns.get(row["ip"])
        evidence = {
            "subnet": subnet_ev[subnet["subnet"]] if subnet is not None else None,
            "ip": {"alerts_seen": _clean(row["alerts_seen"]), "banned": bool(row["banned"]),
                   "last_ban_end": _clean(row["last_ban_end"]), "banned_at_end": bool(row["banned_at_end"]),
                   "real_alerts_since_last_ban": _clean(row["real_alerts_since_last_ban"])},
        }
        if use_asn:
            evidence["asn"] = asn_ev[asn["asn"]] if asn is not None else None
        if use_graph:
            evidence["campaign"] = campaign
        outputs.append({
            "ip": row["ip"],
            "model": MODEL_NAME,
            "flag": bool(subnet is not None and subnet["anomaly"]),
            "summary": _summary(row, subnet, asn, campaign),
            "data_period": period,
            "evidence": evidence,
        })

    ips = data.ips
    stats = {
        "ips": len(ips), "flagged": sum(o["flag"] for o in outputs),
        "no_subnet": int(ips["subnet"].isna().sum()),
        "subnet_not_scored": int(ips["subnet"].map(lambda s: s in subnet_rows and not subnet_rows[s]["scored"]).sum()),
        "networks": {name: {"units": len(df), "scored": int(df["scored"].sum()), "unusual": int(df["anomaly"].sum()),
                            "unusual_ips": int(df.loc[df["anomaly"], "n_ips"].sum()),
                            "ban_flag": int(df["ban_flag"].sum())}
                     for name, df in (("/24", subnets), ("ASN", asns)) if df is not None},
        "banned_ips": int(ips["last_ban_end"].notna().sum()), "banned_at_end": int(ips["banned_at_end"].sum()),
        "carried": float(ips["carried_alerts"].sum()), "seen": int(ips["alerts_seen"].sum()),
        "linked": len(campaigns), "campaigns": len({c["campaign_id"] for c in campaigns.values()}),
        "never_banned_linked": sum(ip not in banned and c["n_banned_neighbours"] > 0 for ip, c in campaigns.items()),
    }
    return outputs, stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=ROOT / "crowdsieve.db", help="source SQLite database")
    parser.add_argument("--until", help="only use alerts received before this time (ISO, UTC)")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "ml" / "grouping", help="output folder")
    parser.add_argument("--no-asn", action="store_true", help="leave the ASN level out")
    parser.add_argument("--no-graph", action="store_true", help="leave the username campaign graph out")
    args = parser.parse_args()

    outputs, s = _build(args.db, args.until, use_asn=not args.no_asn, use_graph=not args.no_graph)
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / "grouping_output.json"
    path.write_text(json.dumps(outputs, ensure_ascii=False, indent=1), encoding="utf-8")

    # Counts only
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
