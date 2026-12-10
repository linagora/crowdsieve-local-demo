"""Dataset: episodes (visits) -> features, hours until the next visit, censored or not."""

import numpy as np
import pandas as pd

from ..common.episodes import build_episodes
from ..common.preprocessing import period_of


def network(ip: pd.Series) -> pd.Series:
    """/24 of an IPv4, first 3 groups of an IPv6."""
    v6 = ip.str.contains(":")
    return ip.str.split(":").str[:3].str.join(":").where(v6, ip.str.rsplit(".", n=1).str[0])


def visits(alerts: pd.DataFrame, coverage: list, tau_s: int) -> pd.DataFrame:
    """One row per visit with its features (known at its end) and its target.

    Target: time_h = hours from the end of the visit to the start of the IP's next visit.
    event = False when we stopped watching first (end of a coverage period): time_h is then
    only a minimum, the visit is censored.
    """
    e = build_episodes(alerts, tau_s)
    e["period"] = period_of(e.start, coverage)
    g = e.groupby("ip")

    # this visit
    e["visit_minutes"] = (e.end - e.start).dt.total_seconds() / 60
    hour = e.end.dt.hour + e.end.dt.minute / 60
    e["hour_sin"], e["hour_cos"] = np.sin(2 * np.pi * hour / 24), np.cos(2 * np.pi * hour / 24)
    e["weekend"] = (e.end.dt.dayofweek >= 5).astype(int)

    # history of the IP: earlier visits only
    e["visit_no"] = g.cumcount() + 1
    e["age_h"] = (e.end - g.start.transform("min")).dt.total_seconds() / 3600
    same_period = e.period.eq(g.period.shift())  # a pause across a hole has an unknown length
    e["prev_gap_h"] = ((e.start - g.end.shift()).dt.total_seconds() / 3600).where(same_period)
    e["mean_prev_gap_h"] = e.groupby("ip").prev_gap_h.transform(lambda s: s.expanding().mean())
    e["bans_so_far"] = g.banned.cumsum()

    # IPs of the same /24 seen so far: one entry per IP (its first visit), so later visits don't leak
    e["net"] = network(e.ip)
    first_seen = e.drop_duplicates("ip").groupby("net").start.apply(lambda s: np.sort(s.values))
    e["net_ips_so_far"] = [first_seen[n].searchsorted(t, side="right") for n, t in zip(e.net, e.end.values)]

    # target
    period_end = pd.Series([coverage[p][1] for p in e.period], index=e.index)
    next_start = g.start.shift(-1)
    e["event"] = next_start.notna() & (next_start <= period_end)
    e["time_h"] = (next_start.where(e.event, period_end) - e.end).dt.total_seconds() / 3600
    return e


def training_rows(v: pd.DataFrame) -> pd.DataFrame:
    """Visits usable for training: some time was watched after them."""
    return v[v.time_h > 0].reset_index(drop=True)
