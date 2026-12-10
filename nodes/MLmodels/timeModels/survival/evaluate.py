"""Evaluation on visits the model never saw: C-index, AUC at several horizons, returns caught by the bans."""

import numpy as np
import pandas as pd
from sksurv.ensemble import RandomSurvivalForest
from sksurv.metrics import concordance_index_censored, cumulative_dynamic_auc

from .ban_policy import ban_lengths, may_be_customer, returns_caught
from .config import BAN_OPTIONS_H, HORIZONS_H, TODAY_BAN_H
from .model import bin_time, make_X, prob_back_by, target


def evaluate(rsf: RandomSurvivalForest, lam: float, train: pd.DataFrame, test: pd.DataFrame) -> dict:
    """C-index: does the model know who comes back first? (0.5 = coin flip, 1 = always right).
    AUC at h: does it separate IPs back within h hours from the others?"""
    risk = rsf.predict(make_X(test))
    c_index = concordance_index_censored(test.event.values, bin_time(test.time_h), risk)[0]
    auc, _ = cumulative_dynamic_auc(target(train), target(test), risk, HORIZONS_H)

    banned = test[test.banned == 1]
    ban_h = ban_lengths(prob_back_by(rsf, banned, BAN_OPTIONS_H), banned, lam)
    caught = lambda h: round(returns_caught(h, banned.event.values, banned.time_h.values), 3)

    # Fair baseline: same customer caps, one fixed length for everyone else, same average ban
    customer = may_be_customer(banned)
    others_h = (ban_h.sum() - TODAY_BAN_H * customer.sum()) / (~customer).sum()
    fixed_with_caps = np.where(customer, TODAY_BAN_H, others_h)

    avg = ban_h.mean()
    return {
        "c_index": round(c_index, 3),
        "auc": {f"{h}h": round(a, 3) for h, a in zip(HORIZONS_H, auc)},
        "share_of_banned_visits_capped_as_possible_customers": round(customer.mean(), 3),
        "returns_caught_by_bans": {
            f"today_{TODAY_BAN_H}h_for_all": caught(np.full(len(banned), TODAY_BAN_H)),
            f"{avg:.0f}h_for_all_no_caps": caught(np.full(len(banned), avg)),
            f"caps_then_{others_h:.0f}h_for_the_others": caught(fixed_with_caps),
            f"caps_then_personalised_(average_{avg:.0f}h)": caught(ban_h),
        },
    }
