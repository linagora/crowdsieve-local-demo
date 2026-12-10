"""Ban policy: predicted return curve -> recommended ban length.

Each IP gets the length L (from BAN_OPTIONS_H) that maximises P(back by L) - lam * L: a longer
ban is only worth it if it catches enough return probability per extra hour. lam is the price
of one ban hour, tuned once on the banned training visits so that the average ban is AVG_BAN_H.
IPs that may be customers never get more than TODAY_BAN_H.
"""

import numpy as np
import pandas as pd

from .config import BAN_OPTIONS_H, MAX_LLNG_SHARE, TODAY_BAN_H

OPTIONS = np.array(BAN_OPTIONS_H)


def may_be_customer(v: pd.DataFrame) -> np.ndarray:
    """Mostly login-portal failures: maybe a customer mistyping a password."""
    return (v.llng > MAX_LLNG_SHARE).values


def ban_lengths(p_back: np.ndarray, v: pd.DataFrame, lam: float) -> np.ndarray:
    """p_back: P(back by each option), one row per visit of v. Returns one ban length (hours) per visit."""
    best = OPTIONS[np.argmax(p_back - lam * OPTIONS[None, :], axis=1)]
    return np.where(may_be_customer(v), np.minimum(best, TODAY_BAN_H), best)


def tune_lambda(p_back: np.ndarray, v: pd.DataFrame, avg_ban_h: float) -> float:
    """Price of one ban hour giving an average ban of avg_ban_h (binary search: higher price, shorter bans)."""
    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if ban_lengths(p_back, v, mid).mean() > avg_ban_h else (lo, mid)
    return hi


def returns_caught(ban_h: np.ndarray, event: np.ndarray, time_h: np.ndarray, within_h: float = 168) -> float:
    """Share of the observed returns (within within_h) that fall inside the ban."""
    returned = event & (time_h <= within_h)
    return (returned & (time_h <= ban_h)).sum() / returned.sum()
