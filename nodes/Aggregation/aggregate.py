"""Aggregation: gather the JSON outputs of the models into one object per IP, for the decision agent.

Input: per model, the list of objects it gave, in the shared format
(ip, model, flag, summary, data_period, evidence). 

  aggregate(outputs)     one object per IP with each model's result
  model_notes(outputs)   per model: what its flag means, which IPs it checks, counts, data period


Usage (from the repository root):
    from nodes.Aggregation.aggregate import aggregate, model_notes
    outputs = {"grouping": [...], "indiv": [...]}     # or read from the models' JSON files
    ips = aggregate(outputs)
    notes = model_notes(outputs)
"""

import argparse
import ipaddress
import json
import sys
from collections import Counter
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]

# What each model's flag means and which IPs it checks, for the decision agent. 
MODEL_NOTES = {
    "grouping": {
        "flag_meaning": "The IP's /24 network is unusual compared with the other /24 networks "
                        "(Isolation Forest on their alerts, machines, scenarios, days and bans).",
        "scope": "Every IP with an alert in the time range. Only IPv4 /24 networks with 2 or more IPs "
                 "get a score; the others are never flagged.",
    },
    "indiv": {
        "flag_meaning": "The IP is likely to come back within 7 days after its ban ends (LightGBM).",
        "scope": "IPs with a 4h ban episode starting in the time range (their latest episode). Its "
                 "data_period is per IP: the 7 days before that episode started.",
    },
    "time": {
        "flag_meaning": "The IP attacks low-and-slow: few alerts per visit, spread over many days and "
                        "machines (low-and-slow score of 0.7 or more, about the top 5%).",
        "scope": "Every IP with an alert in the time range. IPs with fewer than 5 visits have no "
                 "measurable rhythm and are never flagged.",
    },
}

# normalize ip by ipaddress.ip_address
def normalize_ip(value) -> str | None:
    """The IP in standard form, or None if it is not an IP."""
    try:
        return str(ipaddress.ip_address(str(value).strip()))
    except ValueError:
        return None

def _as_list(rows) -> list[dict]:
    return [rows] if isinstance(rows, dict) else list(rows)

# Get the notes for each model.
# means: what its flag means, which IPs it checks, counts and the time range of its data.
def model_notes(outputs: dict, until: str | None = None) -> dict:
    """Per model: what its flag means, its scope, counts and the time range of its data.

    Warns when a model's data ends after `until` (it would have used data from outside the range).
    """
    notes = {}
    for name, rows in outputs.items():
        rows = _as_list(rows)
        periods = [o.get("data_period") or {} for o in rows]
        starts = [p["from"] for p in periods if p.get("from")]
        ends = [p["to"] for p in periods if p.get("to")]
        notes[name] = {
            **MODEL_NOTES.get(name, {"flag_meaning": None, "scope": None}),
            "ips_checked": len(rows),
            "ips_flagged": sum(bool(o.get("flag")) for o in rows),
            "data_period": {"from": min(starts, key=pd.Timestamp) if starts else None,
                            "to": max(ends, key=pd.Timestamp) if ends else None},
        }
        if until and ends:
            limit = pd.Timestamp(until)
            limit = limit.tz_localize("UTC") if limit.tzinfo is None else limit
            if pd.Timestamp(notes[name]["data_period"]["to"]) > limit:
                print(f"WARNING: {name} uses data after until")
    return notes

# main aggregation function
def aggregate(outputs: dict) -> list[dict]:
    """One object per IP, IPs flagged by the most models first.

    {ip, n_flags, models_checked, models_not_checked, results: {model: {flag, summary, data_period,
    evidence}}}. models_not_checked: models given here whose output does not have this IP.
    """
    per_ip: dict[str, dict] = {}
    skipped = Counter()
    for name, rows in outputs.items():
        for o in _as_list(rows):
            ip = normalize_ip(o.get("ip"))
            if ip is None: # if the model's output has a non-IP, skip it and count it
                skipped[name] += 1
                continue
            results = per_ip.setdefault(ip, {})
            if name in results:  # the same IP twice once written in standard form: keep the first
                skipped[name] += 1
                continue
            results[name] = {k: o.get(k) for k in ("flag", "summary", "data_period", "evidence")} # <- 
    for name, n in skipped.items():
        print(f"WARNING: {name}: {n} objects left out (not an IP, or the same IP twice)") 

    out = [{
        "ip": ip,
        "n_flags": sum(bool(r["flag"]) for r in results.values()),
        "models_checked": list(results),
        "models_not_checked": [name for name in outputs if name not in results],
        "results": results,
    } for ip, results in per_ip.items()]
    return sorted(out, key=lambda x: (-x["n_flags"], -len(x["models_checked"]), x["ip"])) # sort by n_flags desc, then by models_checked desc, then by ip asc


# Command line: aggregate the JSON files of models that were run separately (prints counts only)
#   python nodes/Aggregation/aggregate.py grouping=data/ml/grouping/grouping_output.json indiv=data/ml/indiv/indiv_output.json
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("inputs", nargs="+", metavar="NAME=FILE",
                        help="model name and its output JSON file, e.g. grouping=data/ml/grouping/grouping_output.json")
    parser.add_argument("--until", help="end of the time range the models used, to check their data (ISO, UTC)")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "ml" / "aggregate" / "aggregated.json",
                        help="output file")
    args = parser.parse_args()

    outputs = {}
    for item in args.inputs:
        name, sep, file = item.partition("=")
        if not sep or not name or not file:
            sys.exit(f"Expected NAME=FILE, got: {item}")
        if not Path(file).exists():
            sys.exit(f"File not found: {file}")
        outputs[name] = json.loads(Path(file).read_text(encoding="utf-8"))

    notes = model_notes(outputs, args.until)
    ips = aggregate(outputs)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"models": notes, "ips": ips}, ensure_ascii=False, indent=1), encoding="utf-8")

    # Counts only
    for name, n in notes.items():
        print(f"  {name:10} {n['ips_checked']:>7} IPs, {n['ips_flagged']:>6} flagged")
    by_flags = Counter(a["n_flags"] for a in ips)
    by_checked = Counter(len(a["models_checked"]) for a in ips)
    print(f"Aggregated: {len(ips)} IPs")
    print("  flagged by k models: " + ", ".join(f"{k}: {by_flags[k]}" for k in sorted(by_flags)))
    print("  checked by k models: " + ", ".join(f"{k}: {by_checked[k]}" for k in sorted(by_checked)))
    print(f"Written to {args.out}")


if __name__ == "__main__":
    main()
