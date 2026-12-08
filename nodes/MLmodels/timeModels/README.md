# timeModels

Models based on *when* an IP acts, not how much. Both work on **visits**, alerts of one IP less
than 5 minutes apart are one visit (`common/episodes.py`).

| Model | Question | Type | Status |
|---|---|---|---|
| `fingerprints/` | Which IPs attack low-and-slow: few attempts per visit, spread over days and machines? | unsupervised (HDBSCAN + score) | ready |
| `survival/` | When will a banned IP come back, so how long should its ban last? | supervised (Random Survival Forest) | in progress |

## Run

From the repository root, after `merge_dbs.py` (see [`../README.md`](../README.md)):

```bash
python -m nodes.MLmodels.timeModels.fingerprints.run    # -> data/time_fingerprints.json
```

`--data-dir` changes the data folder, `--tau` the visit threshold (seconds).

The model is refitted on every run: run it again when new data comes in.

## Layout

```
common/          shared by both models: load data, build visits, write JSON
fingerprints/    model 1: config, features, clustering, report (JSON records), run
survival/        model 2: config, dataset, model, ban_policy, evaluate, train, run
```

## Good to know

- **Data holes** (periods between two exports) are read from `data/merged_coverage.csv`: pauses
  across a hole are ignored and hole days are not counted.
- **`flag`** (model 1) = low-and-slow score ≥ 0.7, about the top 5% of each run (`fingerprints/config.py`).
- **"Not banned" ≠ harmless**: the SSH time-based scenarios never ban, so many persistent SSH IPs
  were never banned.
