"""Writes the results of a time model as JSON, in the format expected by the aggregator:
one object per IP checked: ip, model, flag, summary, data_period, evidence.
"""

import json
from pathlib import Path

import pandas as pd

# Feature names in the output, readable without the code (the LLM agent reads them)
EVIDENCE_NAMES = {
    "n_episodes": "visits",
    "span_days": "days_with_data_between_first_and_last_visit",
    "active_ratio": "share_of_those_days_with_a_visit",
    "median_gap_h": "median_pause_between_visits_hours",
    "burstiness": "pause_burstiness_-1_regular_0_random_1_bursty",
    "hour_R": "same_hour_of_day_0_round_the_clock_1_always_same_hour",
    "alerts_per_episode": "alerts_per_visit",
    "n_machines": "machines_hit",
    "machines_per_episode": "machines_hit_per_visit",
    "pct_ssh": "share_of_ssh_visits",
}


def summarize(r: pd.Series) -> str:
    """One sentence explaining the result of an IP, for the LLM agent."""
    if not r.measurable:
        visits = "1 visit" if r.n_episodes == 1 else f"{r.n_episodes} visits"
        return f"Only {visits} seen: too few usable pauses to measure a time rhythm."

    active_days = round(r.active_ratio * r.span_days)
    text = (f"Seen on {active_days} of {r.span_days} days with data, on {r.n_machines} machines, "
            f"{r.alerts_per_episode:.1f} alerts per visit, typical pause {r.median_gap_h:.0f} h "
            f"(low-and-slow score {r.score:.3f} out of 1).")
    if r.cluster == -1:
        text += " Its rhythm fits no common behaviour family."
    if r.flag and not r.banned and r.pct_ssh >= 0.5:
        text += " Never banned: mostly SSH alerts, and the SSH time-based scenarios never ban."
    return text


def to_record(ip: str, r: pd.Series, model: str, period: dict) -> dict:
    """Output of one IP."""
    if r.measurable:
        evidence = {"low_and_slow_score_0_to_1": r.score,
                    "rare_behaviour_fits_no_common_family": r.cluster == -1,
                    "already_banned": r.banned,
                    **{name: r[c] for c, name in EVIDENCE_NAMES.items()}}
    else:
        evidence = {"visits": r.n_episodes, "machines_hit": r.n_machines}
    return {"ip": ip, "model": model, "flag": bool(r.flag), "summary": summarize(r),
            "data_period": period, "evidence": evidence}


def write_json(results: pd.DataFrame, model: str, coverage: list, output: Path) -> list:
    """Write one record per row of results (index = IP) to output, and return the records."""
    utc = "%Y-%m-%dT%H:%M:%SZ"
    period = {"from": coverage[0][0].strftime(utc), "to": coverage[-1][1].strftime(utc)}
    records = [to_record(ip, r, model, period) for ip, r in results.iterrows()]
    with open(output, "w") as out:
        json.dump(records, out, indent=2, default=lambda x: x.item())  # .item(): numpy number -> Python
    return records
