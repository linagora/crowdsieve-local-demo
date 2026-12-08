"""The model: HDBSCAN clustering of the time fingerprints, and the low-and-slow score."""

import numpy as np
import pandas as pd
from sklearn.cluster import HDBSCAN
from sklearn.preprocessing import RobustScaler

from .config import FEATURES, FLAG_SCORE, HEAVY_TAILED, MIN_CLUSTER_SIZE, MIN_SAMPLES


def cluster(f: pd.DataFrame) -> np.ndarray:
    """HDBSCAN label of each IP: a family of similar rhythms, or -1 for rare behaviours (noise).

    Density-based on purpose: a rare behaviour such as low-and-slow is not dense, so it ends up
    in the noise rather than being forced into a cluster (as K-means would do).
    """
    X = f[FEATURES].copy()
    X[HEAVY_TAILED] = np.log1p(X[HEAVY_TAILED])
    X = RobustScaler().fit_transform(X)  # median / IQR: not pulled by the extreme IPs we look for
    return HDBSCAN(min_cluster_size=MIN_CLUSTER_SIZE, min_samples=MIN_SAMPLES, copy=False).fit_predict(X)


def low_and_slow_score(f: pd.DataFrame) -> pd.Series:
    """Mean percentile rank (0 to 1) on: long presence, comes back often, many machines, quiet visits.

    Percentile ranks need no scaling and keep every score explainable ("top 5% for persistence").
    """
    ranks = pd.concat([f.span_days.rank(pct=True),
                       f.active_ratio.rank(pct=True),
                       f.n_machines.rank(pct=True),
                       (-f.alerts_per_episode).rank(pct=True)], axis=1)
    return ranks.mean(axis=1)


def apply_model(f: pd.DataFrame) -> pd.DataFrame:
    """Add cluster, score and flag to the fingerprints. Only IPs with a rhythm get a cluster and a score."""
    f = f.copy()
    m = f.measurable
    f.loc[m, "cluster"] = cluster(f[m])
    f.loc[m, "score"] = low_and_slow_score(f[m])
    f["flag"] = f.score >= FLAG_SCORE  # False for the others (NaN score)
    return f
