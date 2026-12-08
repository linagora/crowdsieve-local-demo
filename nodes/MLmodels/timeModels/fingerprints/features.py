"""Features: episodes (visits) -> one time fingerprint per IP."""

import numpy as np
import pandas as pd

from ..common.episodes import build_episodes
from .config import FEATURES, MIN_EPISODES, MIN_GAPS, TAU_S


def fingerprints(alerts: pd.DataFrame, coverage: list, tau_s: int = TAU_S) -> pd.DataFrame:
    """One row per IP, columns FEATURES + measurable (enough visits and pauses to have a rhythm)."""
    e = build_episodes(alerts, tau_s).sort_values(["ip", "start"]).reset_index(drop=True)

    # Pause before each visit. Unknown for the first visit of an IP, and when a hole lies between the two visits
    period_ends = pd.DatetimeIndex([end for _, end in coverage])
    period = pd.Series(period_ends.searchsorted(e.start), index=e.index)  # which period each visit is in
    same_ip_and_period = e.ip.eq(e.ip.shift()) & period.eq(period.shift())
    e["gap_h"] = ((e.start - e.start.shift()).dt.total_seconds() / 3600).where(same_ip_and_period)

    # Hour of the day as a point on a circle, so that 23:00 and 01:00 are close
    angle = 2 * np.pi * (e.start.dt.hour + e.start.dt.minute / 60) / 24
    e["cos"], e["sin"] = np.cos(angle), np.sin(angle)
    e["day"] = e.start.dt.floor("D")

    f = e.groupby("ip").agg(
        n_episodes=("start", "size"),
        n_gaps=("gap_h", "count"),
        first_day=("day", "min"),
        last_day=("day", "max"),
        active_days=("day", "nunique"),
        median_gap_h=("gap_h", "median"),
        mean_gap=("gap_h", "mean"),
        std_gap=("gap_h", "std"),
        mean_cos=("cos", "mean"),
        mean_sin=("sin", "mean"),
        alerts_per_episode=("n_alerts", "mean"),
        machines_per_episode=("n_machines", "mean"),
        pct_ssh=("ssh", "mean"),
    )

    covered_days = pd.DatetimeIndex(sorted({day for start, end in coverage
                                            for day in pd.date_range(start.floor("D"), end.floor("D"))}))
    f["span_days"] = (covered_days.searchsorted(f.last_day, side="right")
                      - covered_days.searchsorted(f.first_day, side="left"))
    f["active_ratio"] = f.active_days / f.span_days
    f["burstiness"] = (f.std_gap - f.mean_gap) / (f.std_gap + f.mean_gap)
    f["hour_R"] = np.hypot(f.mean_cos, f.mean_sin)  # length of the mean vector
    f["n_machines"] = alerts.groupby("ip").machine_id.nunique()

    f["measurable"] = (f.n_episodes >= MIN_EPISODES) & (f.n_gaps >= MIN_GAPS)
    return f[FEATURES + ["measurable"]]
