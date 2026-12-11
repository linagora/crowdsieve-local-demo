# timeModels

Models based on *when* an IP acts, not how much. Both work on **visits**, alerts of one IP less
than 5 minutes apart are one visit (`common/episodes.py`).

| Model | Question | Type | 
|---|---|---|
| `fingerprints/` | Which IPs attack low-and-slow: few attempts per visit, spread over days and machines? | unsupervised (HDBSCAN + score) | 
| `survival/` | When will a banned IP come back, so how long should its ban last? | supervised (Random Survival Forest) | 

## Run

From the repository root, after `merge_dbs.py` (see [`../README.md`](../README.md)):

```bash
python -m nodes.MLmodels.timeModels.fingerprints.run_time  # -> data/ml/time/time_output.json
python -m nodes.MLmodels.timeModels.survival.train      # -> data/survival_rsf.joblib (~5 min, ~3 GB RAM)
python -m nodes.MLmodels.timeModels.survival.run        # -> data/ban_duration.json
```

- **Fingerprints** are refitted on every run: run it again when new data comes in.
- **Survival** is trained rarely (when much new data has come in), then `run` uses the saved model.
  `train` first tests on the last coverage period (data never seen), then refits on everything.

## Layout

```
common/          shared by both models: load data, build visits, write JSON
fingerprints/    model 1: config, features, clustering, report (JSON records), run_time
survival/        model 2: config, dataset, model, ban_policy, evaluate, report, train, run
```

## Good to know

- **Data holes** (periods between two exports) are read from `data/merged_coverage.csv`: pauses
  across a hole are ignored and hole days are not counted.
- **`flag`** (model 1) = low-and-slow score ≥ 0.7, about the top 5% of each run (`fingerprints/config.py`).
- **`flag`** (model 2) = the recommended ban is longer than today's 4 h. Bans average 12 h, long bans go only to the IPs most likely to come back, and IPs that may
  be customers (mostly login-portal failures) never get more than 4 h
  (`survival/config.py`).
- **Model 2 predicts from the end of each IP's last visit**, so it is meant for IPs active now.
