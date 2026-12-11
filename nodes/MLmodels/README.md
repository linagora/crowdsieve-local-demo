# MLmodels

Models that each look at the attacking IPs from one angle, and give their opinion to the aggregator.

## 1. Merge the data (always first)

```bash
python nodes/MLmodels/merge_dbs.py    # data/*.db -> data/merged.db + data/merged_coverage.csv
```

`merged_coverage.csv` gives the period covered by each export: the gaps between them are holes
with no data, and models must not read them as "no attack".

## 2. The models

| Folder | Question | Method | Kind |
|---|---|---|---|
| [`timeModels/`](timeModels/) | Does the IP attack low-and-slow? How long should its ban last? | HDBSCAN + score; Random Survival Forest (in progress) | time |
| `grouping/` | Is the IP's /24 (or ASN) unusual? Is it part of a username campaign? | Isolation Forest + campaign graph | group |
| `indivModel/` | Will a banned IP come back within 7 days after its ban expires? | LightGBM + SHAP | individual |


## 3. Run

From the repository root:

| Model | Command | Output |
|---|---|---|
| time fingerprints | `python -m nodes.MLmodels.timeModels.fingerprints.run_time` | `data/ml/time/time_output.json` |
| ban duration: train | `python -m nodes.MLmodels.timeModels.survival.train` | `data/survival_rsf.joblib` |
| ban duration: predict | `python -m nodes.MLmodels.timeModels.survival.run` | `data/ban_duration.json` |
| grouping | `python nodes/MLmodels/grouping/run_grouping.py` | `data/ml/grouping/grouping_output.json` |
| LightGBM: train | `python train.py` (from `indivModel/`) | `crowdsieve_model/` (model, metrics, dataset) |
| LightGBM: predict | `python LightGBM.py --input <episodes.json>` (from `indivModel/`) | JSON printed to the terminal |


## 4. Output contract

Every model outputs a JSON array with one object per IP checked, including the IPs it does not flag:

| Field | Meaning |
|---|---|
| `ip` | Key used to aggregate the outputs of all models |
| `model` | Name of the model |
| `flag` | `true` if the model finds this IP suspicious |
| `summary` | One sentence explaining why, in English, for the agent |
| `data_period` | Time range of the data used, in UTC |
| `evidence` | Model-specific values (scores, counts), with self-explanatory names |

## Setup

```bash
pip install -r requirements.txt    # from the repository root
```
