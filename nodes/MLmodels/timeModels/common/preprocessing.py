"""Loading and cleaning of the merged CrowdSieve data (data/merged.db + merged_coverage.csv, from merge_dbs.py)."""

import ipaddress
import sqlite3
from contextlib import closing
from pathlib import Path

import numpy as np
import pandas as pd


def read_only(db_path: Path):
    """Connection to db_path that can't modify it, closed at the end of the `with` block."""
    return closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True))


def to_ip(value):
    """The IP in standard form, or None if the value is not an IP."""
    try:
        return str(ipaddress.ip_address(str(value).strip()))
    except ValueError:
        return None


def load_alerts(db_path: Path) -> pd.DataFrame:
    """One row per alert on a single IP: ip, machine_id, scenario, banned, t (UTC)."""
    with read_only(db_path) as con:
        a = pd.read_sql_query(
            "SELECT source_ip, source_value, source_scope, machine_id, scenario, has_decisions AS banned, "
            "start_at FROM alerts", con)
    a = a[a.source_scope.str.lower() == "ip"].copy()  # a range is not one attacker
    a["ip"] = a.source_ip.replace("", np.nan).fillna(a.source_value).map(to_ip)  # LemonLDAP: IP in source_value
    a["t"] = pd.to_datetime(a.start_at, utc=True, errors="coerce", format="mixed")  # when the activity began
    a["machine_id"] = a.machine_id.replace("", np.nan).fillna("unknown")
    a["banned"] = a.banned.fillna(0).astype(int)  # 1 if this alert led to a ban decision
    return a.dropna(subset=["ip", "t"])[["ip", "machine_id", "scenario", "banned", "t"]]


def load_banned_ips(db_path: Path, until: pd.Timestamp | None = None) -> set:
    """IPs with a ban decision (only the decisions made before `until`, if given)."""
    with read_only(db_path) as con:
        d = pd.read_sql_query("SELECT value, created_at FROM decisions WHERE lower(scope) = 'ip'", con)
    if until is not None:
        d = d[pd.to_datetime(d.created_at, utc=True, errors="coerce", format="mixed") < until]
    return set(d.value.map(to_ip).dropna())


def load_coverage(csv_path: Path) -> list:
    """(start, end) of each period with data, oldest first. Between two periods: a hole, no data."""
    c = pd.read_csv(csv_path)
    starts = pd.to_datetime(c.start, utc=True, format="mixed")
    ends = pd.to_datetime(c.end, utc=True, format="mixed")
    return sorted(zip(starts, ends))


def period_of(times: pd.Series, coverage: list) -> pd.Series:
    """Index of the coverage period each time falls in (0 = first period)."""
    ends = pd.DatetimeIndex([end for _, end in coverage])
    return pd.Series(ends.searchsorted(times), index=times.index)
