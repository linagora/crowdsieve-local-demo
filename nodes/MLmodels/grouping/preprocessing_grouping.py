"""Preprocessing for the Grouping model: per-IP, per-/24 and per-ASN tables from the CrowdSieve DB.

Usage (from the repository root):
    from nodes.MLmodels.grouping.preprocessing_grouping import load
    data = load("crowdsieve.db")
    data = load("crowdsieve.db", until="2026-10-01T00:00:00Z")
    data = load("data/merged.db", since="2026-10-01", until="2026-11-01")
    data = load("data/merged.db", days=30)   # last 30 days of the data
    data.ips, data.subnets, data.asns, data.user_links, data.period_start, data.period_end
"""

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import pandas as pd

# Ban handling parameters. The half-life is used to compute the integral of 0.5 ** (age / H) over the banned hours
HALF_LIFE_DAYS = 7
HISTORY_DAYS = 7
# A network is flagged as "quieter than it is" when bans cover more than this share of its IP time
BAN_FLAG_SHARE = 0.2

# Model features
SUBNET_FEATURES = [
    "total_alerts",     # number of all alerts from the /24, including carried ones
    "machines",         # number of distinct machines that saw the /24
    "active_days",      # number of distinct days with at least one alert from the /24
    "active_ratio",     # active_ratio = active_days / period length; kept so that the results stay those validated before
    "n_ips",            # number of distinct IPs of the /24
    "top_ip_share",     # top_ip_share = max(n_alerts of an IP) / total_alerts; 1 = all alerts from one IP
    "mean_ip_days",     # mean_ip_days = mean(n_days of the IPs); n_days = number of distinct days with at least one alert from the IP
    "max_streak_days",  # max_streak_days = max run of consecutive days with at least one alert from the /24
]
ASN_FEATURES = [
    "mean_ip_alerts",   # mean_ip_alerts = mean(n_alerts of the IPs); n_alerts = number of alerts from the IP, including carried ones
    "mean_ip_machines", # mean_ip_machines = mean(n_machines of the IPs); n_machines = number of distinct machines that saw the IP
    "mean_ip_days",     # mean_ip_days = mean(n_days of the IPs); n_days = number of distinct days with at least one alert from the IP
    "multi_agent_share",# multi_agent_share = fraction of the IPs that attack 2 or more machines
]


@dataclass
class GroupingData:
    ips: pd.DataFrame           # one row per IP
    subnets: pd.DataFrame       # one row per IPv4 /24
    asns: pd.DataFrame          # one row per ASN
    user_links: (pd.DataFrame)  # one row per (ip, username), llng/* left out; never written out
    period_start: datetime
    period_end: datetime


## --until -> time
def _parse_time(value: str) -> datetime:
    t = datetime.fromisoformat(value)
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def connect(db_path) -> duckdb.DuckDBPyConnection:
    """In-memory DuckDB with the source attached read-only as `cs`. For PostgreSQL, change the ATTACH."""
    con = duckdb.connect()
    con.execute("INSTALL sqlite; LOAD sqlite; SET TimeZone = 'UTC';")
    con.execute(f"ATTACH '{Path(db_path).as_posix()}' AS cs (TYPE sqlite, READ_ONLY)")
    return con


# --- Alerts of the period --------------------------------------------------------------------------
# TABLE: alerts(id, machine_id, scenario, ip, asn, received_at, has_decisions, context, subnet, day)
# for llng/* alerts, the IP is in source_value, not source_ip; the subnet is the /24 of the IP
ALERTS_SQL = """
CREATE TABLE alerts AS
SELECT *,
       CASE WHEN regexp_full_match(ip, '[0-9]+\\.[0-9]+\\.[0-9]+\\.[0-9]+')
            THEN regexp_replace(ip, '\\.[0-9]+$', '.0/24') END AS subnet,
       received_at::DATE AS day
FROM (
    SELECT id, machine_id, scenario,
           coalesce(source_ip, CASE WHEN lower(source_scope) = 'ip' THEN source_value END) AS ip,
           source_as_number AS asn,
           TRY_CAST(received_at AS TIMESTAMPTZ) AS received_at,
           has_decisions::BOOLEAN AS has_decisions,
           CAST(raw_json->'context' AS JSON[]) AS context
    FROM cs.alerts
)
WHERE ip IS NOT NULL AND received_at IS NOT NULL {time_filter}
"""

# --- Ban windows -----------------------------------------------------------------------------------

# Go-style durations as CrowdSec writes them, e.g. "4h", "167h59m58.5s", "-1m3s" (already expired)
_UNIT_SECONDS = {
    "h": 3600,
    "m": 60,
    "s": 1,
    "ms": 1e-3,
    "us": 1e-6,
    "µs": 1e-6,
    "ns": 1e-9,
}
_PART = re.compile(r"(\d+(?:\.\d+)?)(ms|us|µs|ns|h|m|s)")


def duration_hours(text):
    """Hours of a Go-style duration, or None if it cannot be read."""
    if text is None:
        return None
    body = text.strip()
    sign = -1 if body.startswith("-") else 1
    body = body.lstrip("+-")
    parts = _PART.findall(body)
    if not parts or "".join(n + u for n, u in parts) != body:
        return None
    return sign * sum(float(n) * _UNIT_SECONDS[u] for n, u in parts) / 3600


# ip4 -> integer for range decisions, SQL function.
IP4_MACRO = r"""
CREATE OR REPLACE MACRO ip4(s) AS CASE WHEN regexp_full_match(s, '\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}') THEN
    TRY_CAST(split_part(s, '.', 1) AS BIGINT) * 16777216 + TRY_CAST(split_part(s, '.', 2) AS BIGINT) * 65536
  + TRY_CAST(split_part(s, '.', 3) AS BIGINT) * 256 + TRY_CAST(split_part(s, '.', 4) AS BIGINT) END
"""

# One row per (decision, IP it applies to); only bans that started before the end of the period
# TABLE: bans(ip, t_start, t_end)
BANS_SQL = """
CREATE TABLE bans AS
WITH dec AS (
    SELECT lower(d.scope) AS scope, d.value, m.hours,
           coalesce(TRY_CAST(d.created_at AS TIMESTAMPTZ), al.received_at) AS t_start,
           CASE WHEN lower(d.scope) = 'range' THEN ip4(split_part(d.value, '/', 1)) END AS net,
           CASE WHEN lower(d.scope) = 'range' THEN TRY_CAST(split_part(d.value, '/', 2) AS INTEGER) END AS plen
    FROM cs.decisions d
    LEFT JOIN durations m ON m.duration IS NOT DISTINCT FROM d.duration
    LEFT JOIN alerts al ON al.id = d.alert_id
),
ok AS (
    SELECT *, t_start + to_microseconds(CAST(hours * 3600e6 AS BIGINT)) AS t_end
    FROM dec WHERE hours > 0 AND t_start IS NOT NULL AND t_start <= $period_end
),
ips AS (SELECT DISTINCT ip, ip4(ip) AS n FROM alerts)
SELECT value AS ip, t_start, t_end FROM ok WHERE scope = 'ip'
UNION ALL
SELECT i.ip, o.t_start, o.t_end
FROM ok o JOIN ips i
  ON o.scope = 'range' AND o.net IS NOT NULL AND o.plen BETWEEN 0 AND 32 AND i.n IS NOT NULL
 AND i.n // (1::BIGINT << (32 - o.plen)) = o.net // (1::BIGINT << (32 - o.plen))
"""

# Merge overlapping bans of the same IP (gaps and islands)
# e.g. 1h ban at 10:00, 2h ban at 10:30 -> one ban from 10:00 to 12:30
# TABLE: windows(ip, t_start, t_end)
WINDOWS_SQL = """
CREATE TABLE windows AS
WITH s AS (
    SELECT ip, t_start, t_end,
           max(t_end) OVER (PARTITION BY ip ORDER BY t_start, t_end
                            ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS prev_end
    FROM bans
), g AS (
    SELECT *, sum(CASE WHEN prev_end IS NULL OR t_start > prev_end THEN 1 ELSE 0 END)
                  OVER (PARTITION BY ip ORDER BY t_start, t_end ROWS UNBOUNDED PRECEDING) AS grp
    FROM s
)
SELECT ip, min(t_start) AS t_start, max(t_end) AS t_end FROM g GROUP BY ip, grp
"""

# Alerts a ban may have hidden, per IP: rate before the ban x integral of 0.5 ** (age / H) over the
# banned hours inside the period (age = time since the ban started)
# TABLE: carry(ip, carried, banned_hours)
CARRY_SQL = """
CREATE TABLE carry AS
WITH w AS (
    SELECT ip, t_start, greatest(t_start, $period_start) AS s_in, least(t_end, $period_end) AS e_in
    FROM windows WHERE t_end > $period_start
),
r AS (
    SELECT w.ip, w.t_start, w.s_in, w.e_in, count(a.id) / $history_hours AS rate
    FROM w LEFT JOIN alerts a
      ON a.ip = w.ip AND a.received_at <= w.t_start
     AND a.received_at >= w.t_start - to_microseconds(CAST($history_hours * 3600e6 AS BIGINT))
    GROUP BY ALL
)
SELECT ip,
       sum(rate * $h / ln(2) * (pow(0.5, (epoch(s_in) - epoch(t_start)) / 3600 / $h)
                              - pow(0.5, (epoch(e_in) - epoch(t_start)) / 3600 / $h))) AS carried,
       sum((epoch(e_in) - epoch(s_in)) / 3600) AS banned_hours
FROM r GROUP BY ip
"""

# --- Per IP ----------------------------------------------------------------------------------------
# one row per IP, with the number of alerts seen, the number of carried alerts, the last ban end,
# and the number of real alerts since that end (0 if the IP had no ban)
IPS_SQL = """
WITH last_ban AS (SELECT ip, max(t_end) AS last_ban_end FROM windows GROUP BY ip)
SELECT a.ip, any_value(a.subnet) AS subnet, any_value(a.asn) AS asn,
       count(*) AS alerts_seen,
       bool_or(a.has_decisions) AS banned,
       coalesce(any_value(c.carried), 0) AS carried_alerts,
       any_value(l.last_ban_end) AS last_ban_end,
       coalesce(any_value(l.last_ban_end) > $period_end, false) AS banned_at_end,
       count(*) FILTER (WHERE a.received_at >= l.last_ban_end) AS real_alerts_since_last_ban
FROM alerts a
LEFT JOIN carry c ON c.ip = a.ip
LEFT JOIN last_ban l ON l.ip = a.ip
GROUP BY a.ip
ORDER BY a.ip
"""

# --- Per network (/24 or ASN) ----------------------------------------------------------------------
# one row per /24 or ASN, with the features of the model and the evidence columns
NETWORK_SQL = """
WITH b AS (SELECT {unit} AS unit, * FROM alerts WHERE {unit} IS NOT NULL),
per_ip AS (
    SELECT unit, b.ip, count(*) + coalesce(any_value(c.carried), 0) AS n_alerts,
           count(DISTINCT day) AS n_days, count(DISTINCT machine_id) AS n_machines,
           bool_or(has_decisions) AS banned,
           coalesce(any_value(c.carried), 0) AS carried,
           coalesce(any_value(c.banned_hours), 0) AS banned_hours
    FROM b LEFT JOIN carry c ON c.ip = b.ip
    GROUP BY unit, b.ip
),
-- Consecutive active days: day minus its rank is constant within a run of consecutive days
runs AS (
    SELECT unit, count(*) AS run_days
    FROM (SELECT unit, day - (row_number() OVER (PARTITION BY unit ORDER BY day))::INT AS run
          FROM (SELECT DISTINCT unit, day FROM b))
    GROUP BY unit, run
),
activity AS (
    SELECT unit, count(*) AS total_alerts_seen, count(DISTINCT machine_id) AS machines,
           count(DISTINCT day) AS active_days
    FROM b GROUP BY unit
),
members AS (
    SELECT unit,
           count(*)                       AS n_ips,
           sum(n_alerts)                  AS total_alerts,
           max(n_alerts) / sum(n_alerts)  AS top_ip_share,
           avg(n_alerts)                  AS mean_ip_alerts,
           avg(n_machines)                AS mean_ip_machines,
           avg(n_days)                    AS mean_ip_days,
           avg((n_machines >= 2)::INT)    AS multi_agent_share,
           count(*) FILTER (WHERE banned) AS n_banned_ips,
           sum(carried)                   AS carried_alerts,
           sum(banned_hours)              AS banned_hours
    FROM per_ip GROUP BY unit
)
SELECT a.unit AS {unit}, m.n_ips, m.total_alerts, a.machines, a.active_days,
       a.active_days / $period_days AS active_ratio,
       m.top_ip_share, m.mean_ip_alerts, m.mean_ip_machines, m.mean_ip_days, m.multi_agent_share,
       r.max_streak_days,
       -- evidence, not model features
       m.n_banned_ips, a.total_alerts_seen, m.carried_alerts,
       m.banned_hours / nullif(m.n_ips * $period_hours, 0) AS banned_share
FROM activity a
JOIN members m USING (unit)
JOIN (SELECT unit, max(run_days) AS max_streak_days FROM runs GROUP BY unit) r USING (unit)
ORDER BY a.unit
"""

# --- Username links (campaign graph) ---------------------------------------------------------------

# One row per (IP, username tried). Context values are JSON arrays stored as strings, e.g. "[\"root\"]".
# llng/* (LemonLDAP::NG portal) alerts are left out: their usernames are the staff's own logins, so
# sharing one is no sign of a common attack wordlist.
USER_LINKS_SQL = """
SELECT DISTINCT a.ip, v.value AS username
FROM alerts a, unnest(a.context) AS t(c), unnest(CAST(json(c->>'value') AS VARCHAR[])) AS v(value)
WHERE c->>'key' = 'target_user' AND v.value <> '' AND NOT starts_with(coalesce(a.scenario, ''), 'llng/')
ORDER BY a.ip, username
"""


def load(
    db_path,
    until: str | None = None,
    half_life_days: float = HALF_LIFE_DAYS,
    history_days: float = HISTORY_DAYS,
    since: str | None = None,
    days: float | None = None,
) -> GroupingData:
    """Read the database once and build the per-IP, per-/24 and per-ASN tables of one batch.

    Alerts used: received in [since, until), then only the last `days` days before the last alert
    of that range. All three are optional (default: all the alerts of the database).

    1. connect -> ALERTS_SQL (+ days) -> period_start, period_end
    2. distinct durations -> durations table
    3. IP4_MACRO -> BANS_SQL -> WINDOWS_SQL -> CARRY_SQL
    4. IPS_SQL, NETWORK_SQL (subnet, asn) -> pandas tables, then add ban_flag
    5. USER_LINKS_SQL -> pandas table, and return everything as GroupingData
    """
    con = connect(db_path)
    time_filter = ""
    if since:
        time_filter += f" AND received_at >= '{_parse_time(since).isoformat()}'::TIMESTAMPTZ"
    if until:
        time_filter += f" AND received_at < '{_parse_time(until).isoformat()}'::TIMESTAMPTZ"
    con.execute(ALERTS_SQL.format(time_filter=time_filter))
    if days:
        # The last `days` days before the last alert (the data is fixed: no now())
        con.execute(
            "DELETE FROM alerts WHERE received_at < (SELECT max(received_at) FROM alerts) "
            "- to_microseconds(CAST($seconds * 1e6 AS BIGINT))",
            {"seconds": float(days) * 86400},
        )
    period_start, period_end = con.execute(
        "SELECT min(received_at), max(received_at) FROM alerts"
    ).fetchone()
    if period_start is None:
        raise ValueError("no alert in the period")
    period_hours = max((period_end - period_start).total_seconds() / 3600, 1e-9)

    # Ban windows (durations are parsed in Python)
    distinct = [
        r[0]
        for r in con.execute("SELECT DISTINCT duration FROM cs.decisions").fetchall()
    ]
    con.register(
        "durations",
        pd.DataFrame(
            {
                "duration": pd.Series(distinct, dtype="object"),
                "hours": pd.Series(
                    [duration_hours(d) for d in distinct], dtype="float64"
                ),
            }
        ),
    )
    con.execute(IP4_MACRO)
    con.execute(BANS_SQL, {"period_end": period_end})
    con.execute(WINDOWS_SQL)
    con.execute(
        CARRY_SQL,
        {
            "period_start": period_start,
            "period_end": period_end,
            "history_hours": float(history_days * 24),
            "h": float(half_life_days * 24),
        },
    )

    ips = con.execute(IPS_SQL, {"period_end": period_end}).df()
    params = {"period_days": period_hours / 24, "period_hours": period_hours}
    subnets = con.execute(NETWORK_SQL.format(unit="subnet"), params).df()
    asns = con.execute(NETWORK_SQL.format(unit="asn"), params).df()
    for df in (subnets, asns):
        df["ban_flag"] = df["banned_share"].fillna(0) > BAN_FLAG_SHARE
    user_links = con.execute(USER_LINKS_SQL).df()
    con.close()
    return GroupingData(ips, subnets, asns, user_links, period_start, period_end)
