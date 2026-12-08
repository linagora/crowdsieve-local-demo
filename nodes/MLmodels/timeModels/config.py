"""Settings of time model 1: Clustering on time fingerprints"""

from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[3] / "data"  # merged.db and merged_coverage.csv
MODEL_NAME = "time_fingerprints"

TAU_S = 300       # a pause longer than 5 min starts a new episode (calculed based on the valley of the gap histogram in the previous exploration notebook)
MIN_EPISODES = 5  # below this, an IP has no rhythm to measure
MIN_GAPS = 4      # gaps needed for a standard deviation that means something
FLAG_SCORE = 0.7  # low-and-slow score from which an IP is flagged (about the top 5%)

FEATURES = [
    "n_episodes",            # number of visits
    "span_days",             # days with data between the first and the last visit
    "active_ratio",          # share of those days with at least one visit
    "median_gap_h",          # typical pause between two visits
    "burstiness",            # (std - mean) / (std + mean) of the pauses: -1 periodic, 0 random, +1 bursty
    "hour_R",                # 1 = always at the same hour of the day, 0 = spread round the clock
    "alerts_per_episode",    # how loud a visit is
    "n_machines",            # distinct machines hit in total
    "machines_per_episode",  # distinct machines hit per visit
    "pct_ssh",               # share of SSH alerts (context: SSH time-based scenarios never ban)
]
HEAVY_TAILED = ["n_episodes", "span_days", "median_gap_h", "alerts_per_episode",
                "n_machines", "machines_per_episode"]

# HDBSCAN: the same 2 clusters came out for every min_cluster_size tried (15 to 60)
MIN_CLUSTER_SIZE = 25
MIN_SAMPLES = 10
