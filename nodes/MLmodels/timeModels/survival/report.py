"""Output of model 2 for the aggregator: one record per IP (flag, summary, evidence)."""

import pandas as pd

from .config import MAX_LLNG_SHARE, MODEL_NAME, TODAY_BAN_H


def summarize(r: pd.Series) -> str:
    """One sentence explaining the result of an IP, for the LLM agent."""
    text = (f"After its last visit, predicted chance to come back: {r.p_4h:.0%} within 4 h, "
            f"{r.p_24h:.0%} within 24 h, {r.p_7d:.0%} within 7 days. "
            f"Recommended ban: {r.ban_h} h (today: {TODAY_BAN_H} h).")
    if r.llng > MAX_LLNG_SHARE:
        text += " Kept short: mostly login-portal failures, it may be a customer mistyping a password."
    return text


def to_record(r: pd.Series, period: dict) -> dict:
    """Output of one IP."""
    return {"ip": r.ip, "model": MODEL_NAME, "flag": bool(r.ban_h > TODAY_BAN_H), "summary": summarize(r),
            "data_period": period,
            "evidence": {"recommended_ban_hours": r.ban_h,
                         "prob_back_within_4h": r.p_4h,
                         "prob_back_within_24h": r.p_24h,
                         "prob_back_within_7_days": r.p_7d,
                         "last_visit_end_utc": r.end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "visits_so_far": r.visit_no,
                         "banned_at_last_visit": bool(r.banned)}}


def to_records(results: pd.DataFrame, period: dict) -> list:
    return [to_record(r, period) for _, r in results.iterrows()]
