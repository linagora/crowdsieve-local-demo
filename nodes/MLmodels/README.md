# MLmodels

Models that each look at the attacking alert from one angle, and give their opinion to the aggregator.

## 1. Merge the data (always first)

```bash
python nodes/MLmodels/merge_dbs.py    # data/*.db -> data/merged.db + data/merged_coverage.csv
```

`merged_coverage.csv` gives the period covered by each export: the gaps between them are holes
with no data, and models must not read them as "no attack".


## 2. Contents

| Path | What it does |
|---|---|
| `merge_dbs.py` | Merges the CrowdSieve exports into one database || 
| [`timeModels/`](timeModels/) | Models based on *when* IPs act: low-and-slow detection, ban duration |

## 3. Output contract

Every model writes a JSON array with one object per IP checked, including the IPs it does not flag:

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
