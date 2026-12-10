"""The model: train, save and load the Random Survival Forest, predict a return curve per visit."""

from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sksurv.ensemble import RandomSurvivalForest
from sksurv.util import Surv

from .config import FEATURES, LOG_FEATURES, RSF_PARAMS


def make_X(v: pd.DataFrame) -> pd.DataFrame:
    """Model input: features, with log on the heavy-tailed counts and no missing values."""
    X = v[FEATURES].astype(float).copy()
    X["first_visit"] = X.prev_gap_h.isna().astype(float)  # no previous pause known
    X[["prev_gap_h", "mean_prev_gap_h"]] = X[["prev_gap_h", "mean_prev_gap_h"]].fillna(0)
    X[LOG_FEATURES] = np.log1p(X[LOG_FEATURES].clip(lower=0))
    return X


def bin_time(t) -> np.ndarray:
    """Round times up to a grid (15 min up to 1 day, 1 h up to 7 days, 6 h after): the forest fits in memory."""
    t = np.asarray(t)
    return np.where(t <= 24, np.ceil(t * 4) / 4, np.where(t <= 168, np.ceil(t), np.ceil(t / 6) * 6))


def target(v: pd.DataFrame) -> np.ndarray:
    """(event, time) pairs, the format scikit-survival expects."""
    return Surv.from_arrays(v.event.values, bin_time(v.time_h))


def fit(v: pd.DataFrame) -> RandomSurvivalForest:
    return RandomSurvivalForest(**RSF_PARAMS).fit(make_X(v), target(v))


def prob_back_by(rsf: RandomSurvivalForest, v: pd.DataFrame, hours) -> np.ndarray:
    """P(the IP is back by each of these hours), one row per visit, one column per hour."""
    survival = rsf.predict_survival_function(make_X(v), return_array=True)  # P(not back yet) on rsf.unique_times_
    cols = np.searchsorted(rsf.unique_times_, hours, side="right") - 1
    return 1 - survival[:, np.clip(cols, 0, None)]


def save(bundle: dict, path: Path) -> None:
    joblib.dump(bundle, path, compress=3)  # ~110 MB instead of ~1 GB


def load(path: Path) -> dict:
    return joblib.load(path)
