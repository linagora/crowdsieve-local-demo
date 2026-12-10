"""Alerts -> episodes (visits): the unit both time models work on."""

import pandas as pd


def build_episodes(alerts: pd.DataFrame, tau_s: int) -> pd.DataFrame:
    """Merge the alerts of each IP into episodes: a new episode starts after a pause > tau_s.

    One attacker action often fires several alerts within seconds (several machines, several
    scenarios). Time must be measured between visits, not between these duplicates.
    Rows are sorted by ip, then start.
    """
    a = alerts.sort_values(["ip", "t"])
    gap = a.groupby("ip").t.diff().dt.total_seconds()  # NaN on the first alert of each IP
    a = a.assign(episode=(gap.isna() | (gap > tau_s)).cumsum(),  # +1 at each new episode = unique id
                 ssh=a.scenario.str.contains("ssh", na=False),
                 llng=a.scenario.str.startswith("llng", na=False),  # LemonLDAP (login portal)
                 new_machine=~a.duplicated(["ip", "machine_id"]))   # first alert of the IP on this machine
    a["machines_so_far"] = a.groupby("ip").new_machine.cumsum()
    return (a.groupby("episode")
             .agg(ip=("ip", "first"),
                  start=("t", "min"),
                  end=("t", "max"),
                  n_alerts=("t", "size"),
                  n_machines=("machine_id", "nunique"),
                  n_scenarios=("scenario", "nunique"),
                  ssh=("ssh", "mean"),
                  llng=("llng", "mean"),
                  banned=("banned", "max"),
                  machines_so_far=("machines_so_far", "max"))
             .reset_index(drop=True))
