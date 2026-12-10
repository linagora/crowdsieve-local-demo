"""Settings of time model 2: Random Survival Forest for the ban duration."""

from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[4] / "data"  # merged.db and merged_coverage.csv
MODEL_FILE = "survival_rsf.joblib"                        # trained model, saved in DATA_DIR (real data: never commit)
MODEL_NAME = "ban_duration_survival"

TAU_S = 300  # same visit definition as model 1

# What we know at the end of a visit: only the past, never the future
FEATURES = [
    "n_alerts", "n_machines", "n_scenarios", "visit_minutes",  # this visit: how loud, how wide, how varied, how long
    "ssh", "llng", "banned",                                   # attack type (rest = web), banned at this visit?
    "hour_sin", "hour_cos", "weekend",                         # when (hour on a circle)
    "visit_no", "age_h", "prev_gap_h", "mean_prev_gap_h",      # history of the IP
    "machines_so_far", "bans_so_far", "net_ips_so_far",        # spread so far: machines, bans, IPs of its /24
]
LOG_FEATURES = ["n_alerts", "n_machines", "visit_minutes", "visit_no", "age_h", "prev_gap_h",
                "mean_prev_gap_h", "machines_so_far", "bans_so_far", "net_ips_so_far"]

RSF_PARAMS = {"n_estimators": 200, "min_samples_leaf": 30, "max_features": "sqrt", "n_jobs": -1, "random_state": 0}

HORIZONS_H = [1, 4, 6, 24, 72, 168]  # evaluation: AUC at these horizons

# Ban policy: each IP gets one of these lengths, the average over banned visits is AVG_BAN_H.
BAN_OPTIONS_H = [4, 6, 8, 12, 18, 24, 36, 48, 72, 120, 168]
AVG_BAN_H = 12
TODAY_BAN_H = 4  # current CrowdSec ban length: flag = the model recommends longer

# Never longer than TODAY_BAN_H for IPs that may be customers:
MAX_LLNG_SHARE = 0.5  # mostly LemonLDAP login failures: maybe a customer mistyping a password
