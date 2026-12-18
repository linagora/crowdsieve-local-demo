"""Read the pipeline result files and turn them into the API shapes.

The only place that knows the file formats: if the pipeline output changes, only this file changes.
Every file is optional; missing parts come out as null / not_judged. All are written by main_min.py:

  aggregated.json   {"models": {name: note}, "ips": [{ip, n_flags, models_checked, models_not_checked, results}]}
  decisions.json    system/ban.py, the IPs judged in the last run: [{ip, ban, already_banned, confidence,
                    reason}], and for a ban also {recommended_ban_hours (survival model), ban_hours,
                    reviewed, duration_reason (the agent's second prompt, on the survival duration)}
  last_run.json     {"processed_until": ...}
"""

import ipaddress
import json
from dataclasses import dataclass, field
from pathlib import Path

from . import config
from .schemas import (AgentDecision, BanDuration, CrowdSecDecision, IpDetail, IpSummary, ModelNote,
                      ModelResult, RunCounts, RunInfo)


def normalize_ip(value) -> str | None:
    """The IP in standard form (as aggregate.py writes it), or None."""
    try:
        return str(ipaddress.ip_address(str(value).strip()))
    except ValueError:
        return None


# --- Files, read again only when they change -----------------------------------------------------

_cache: dict[Path, tuple[float, object]] = {}

# check the update time, and read the file only if it changed since the last read. 
def _read_json(path: Path):
    """Parsed content of a JSON file, or None if missing. Cached until the file changes."""
    try:
        mtime = path.stat().st_mtime
    except FileNotFoundError:
        return None
    cached = _cache.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):  # being written by a pipeline run: keep the last copy
        return cached[1] if cached else None
    _cache[path] = (mtime, data)
    return data


def _by_ip(rows) -> dict[str, dict]:
    """{ip: row} from a list of dicts with an "ip" key (first row wins)."""
    out = {}
    for row in rows or []:
        ip = normalize_ip(row.get("ip")) if isinstance(row, dict) else None
        if ip and ip not in out:
            out[ip] = row
    return out


@dataclass
class Results:
    notes: dict = field(default_factory=dict)
    aggregated: dict = field(default_factory=dict)  # ip -> aggregate entry
    decisions: dict = field(default_factory=dict)   # ip -> decision (with its ban duration)
    processed_until: str | None = None
    files: dict = field(default_factory=dict)


def load() -> Results:
    agg = _read_json(config.AGGREGATED_FILE) or {}
    decisions = _read_json(config.DECISIONS_FILE)
    if isinstance(decisions, dict):  # also accept {"decisions": [...]}, the agent's raw answer
        decisions = decisions.get("decisions")
    last_run = _read_json(config.LAST_RUN_FILE) or {}
    return Results(
        notes=agg.get("models") or {},
        aggregated=_by_ip(agg.get("ips")),
        decisions=_by_ip(decisions),
        processed_until=last_run.get("processed_until"),
        files={name: path.exists() for name, path in (
            ("aggregated", config.AGGREGATED_FILE), ("decisions", config.DECISIONS_FILE),
            ("last_run", config.LAST_RUN_FILE))},
    )


# --- Shapes --------------------------------------------------------------------------------------

def _status(decision: dict | None) -> str:
    if decision is None:
        return "not_judged"
    return "ban" if decision.get("ban") is True else "no_ban"


def _duration(ip: str, r: Results) -> BanDuration:
    """Ban duration of a banned IP. ban_hours is the agent's answer to its second prompt; when it gave
    none (reviewed false), ban.py keeps the survival model's duration. An IP without a survival
    duration is not asked (no ban_hours): 4 h."""
    d = r.decisions.get(ip) or {}
    recommended = d.get("recommended_ban_hours")
    hours = d.get("ban_hours")
    if d.get("reviewed") and isinstance(hours, int):
        source = "review"
    elif isinstance(recommended, int):
        hours, source = recommended, "survival"
    else:
        hours, source = config.DEFAULT_BAN_HOURS, "default"
    return BanDuration(hours=hours, source=source, recommended_hours=recommended,
                       reviewed=d.get("reviewed"), review_reason=d.get("duration_reason"))


def _flagged_by(entry: dict | None) -> list[str]:
    return [name for name, res in ((entry or {}).get("results") or {}).items() if (res or {}).get("flag")]


def _ips(r: Results) -> list[str]:
    """IPs to show: judged by the agent, else flagged by at least one model."""
    if r.decisions:
        return list(r.decisions)
    return [ip for ip, entry in r.aggregated.items() if entry.get("n_flags", 0) >= 1]


def summary(ip: str, r: Results) -> IpSummary:
    entry, decision = r.aggregated.get(ip), r.decisions.get(ip)
    status = _status(decision)
    return IpSummary(ip=ip, status=status,
                     duration=f"{_duration(ip, r).hours}h" if status == "ban" else None,
                     confidence=(decision or {}).get("confidence"),
                     n_flags=(entry or {}).get("n_flags", 0), flagged_by=_flagged_by(entry))


_ORDER = {"ban": 0, "no_ban": 1, "not_judged": 2}


def summaries(r: Results, status: str | None = None, model: str | None = None) -> list[IpSummary]:
    """Bans first, then by confidence and number of flags."""
    items = [summary(ip, r) for ip in _ips(r)]
    if status:
        items = [s for s in items if s.status == status]
    if model:
        items = [s for s in items if model in s.flagged_by]
    return sorted(items, key=lambda s: (_ORDER[s.status], -(s.confidence or 0), -s.n_flags, s.ip))


def detail(ip: str, r: Results) -> IpDetail | None:
    entry, decision = r.aggregated.get(ip), r.decisions.get(ip)
    if entry is None and decision is None:
        return None
    status = _status(decision)
    duration = _duration(ip, r) if status == "ban" else None
    results = (entry or {}).get("results") or {}
    names = list(r.notes) or list(results)
    return IpDetail(
        ip=ip, status=status,
        proposal=CrowdSecDecision(value=ip, duration=f"{duration.hours}h") if duration else None,
        decision=AgentDecision(ban=decision.get("ban") is True, already_banned=decision.get("already_banned"),
                               confidence=decision.get("confidence"), reason=decision.get("reason"))
        if decision else None,
        duration=duration,
        n_flags=(entry or {}).get("n_flags", 0),
        models={name: ModelResult(**results[name]) if name in results else None for name in names},
        models_not_checked=(entry or {}).get("models_not_checked", [n for n in names if n not in results]),
    )


def run_info(r: Results) -> RunInfo:
    statuses = [_status(d) for d in r.decisions.values()]
    return RunInfo(
        processed_until=r.processed_until,
        files=r.files,
        models={name: ModelNote(**{k: v for k, v in note.items() if k in ModelNote.model_fields})
                for name, note in r.notes.items()},
        counts=RunCounts(ips_aggregated=len(r.aggregated),
                         ips_flagged=sum(1 for e in r.aggregated.values() if e.get("n_flags", 0) >= 1),
                         judged=len(r.decisions), ban=statuses.count("ban"), no_ban=statuses.count("no_ban")),
    )
