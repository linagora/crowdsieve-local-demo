"""Run the pipeline from the web: a separate process (not an import), one run at a time.

A separate process keeps the models' memory and errors out of the web server, and the command can be
swapped for the final main (WEB_PIPELINE_CMD) without changing the web code. The run writes its result
files, which the pages read as usual. The state is kept in memory: it is lost if the server restarts.

Progress: only the lines of the log that match a known pattern of main_min.py / ban.py are used, and
the agents' per-IP lines are only counted. Anything else (e.g. an error, which may hold data values)
stays in the log file.
"""

import os
import re
import shlex
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .schemas import PipelineStatus

_lock = threading.Lock()
_status = PipelineStatus(state="idle")
_process: subprocess.Popen | None = None
_log_path: Path | None = None
_stop_requested = False

# Lines of main_min.py shown as they are (the last one of each key), in the order they first appear
PROGRESS_LINES = [
    re.compile(r"^(?P<key>grouping|indiv|time|aggregation)\s+ran in [\d.]+ s$"),
    re.compile(r"^(?P<key>grouping|indiv|time)\s+\d+ IPs,\s+\d+ flagged$"),
    re.compile(r"^(?P<key>Aggregated): \d+ IPs; flagged by k models: [\d:, ]*$"),
    re.compile(r"^(?P<key>New alerts since) [\d\-T:.Z+ ]+: \d+, from \d+ IPs$"),
    re.compile(r"^(?P<key>No last run): every flagged IP is judged$"),
    re.compile(r"^(?P<key>Nothing new): models and agents not run$"),
    re.compile(r"^(?P<key>IPs to judge): \d+$"),
    re.compile(r"^(?P<key>Decisions): \d+ of \d+ IPs, banned: \d+"),  # " -> <path>" is cut off
    re.compile(r"^(?P<key>Last run saved)"),                             # " to <path>" is cut off
    re.compile(r"^(?P<key>Total): [\d.]+ s$"),
]
# Steps of system/ban.py: a header, then one line per IP ("[ 12.3 s] #k/n ..."), counted, never shown
# "Durations" is the agent's second prompt (final ban duration); "Review agent" was its name before the
# two agents were merged into one, still read for the logs of older runs
STEP_HEADER = re.compile(r"^(?P<step>Decision agent|Survival model|Durations|Review agent): (?P<n>\d+) (banned )?IPs")
STEP_LINE = re.compile(r"^\[\s*(?P<s>[\d.]+) s\]\s+(?P<rest>.+)$")
DECIDED = re.compile(r"^#\d+/\d+ (?P<answer>BAN|no ban)\s+\(confidence [^)]*\)$")
NO_ANSWER = re.compile(r"^#\d+/\d+ no valid answer: not banned$")
SURVIVAL = re.compile(r"^(?P<k>\d+)/(?P<n>\d+) have a recommended duration$")
REVIEWED = re.compile(r"^#\d+/\d+ survival \S+ h -> ban \d+ h"
                      r"(?P<kept> \((?:no valid answer|not reviewed): survival kept\))?$")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def command(days: int) -> list[str]:
    """The command line, placeholders filled in after splitting (so Windows paths stay whole)."""
    values = {"python": sys.executable, "days": str(days), "results_dir": config.RESULTS_DIR.as_posix()}
    return [part.format(**values) for part in shlex.split(config.PIPELINE_CMD)]


def _step_text(step: str, c: dict) -> str:
    """One line per agent step, from the counts of its per-IP lines."""
    took = f" ({c['s']:.0f} s)" if c["s"] is not None else ""
    if step == "Decision agent":
        done = c["ban"] + c["no_ban"] + c["no_answer"]
        return (f"Decision agent: {done}/{c['n']} IPs answered (ban {c['ban']}, no ban {c['no_ban']}, "
                f"no valid answer {c['no_answer']}){took}")
    if step == "Survival model":
        if c["k"] is None:
            return f"Survival model: {c['n']} banned IPs..."
        return f"Survival model: {c['k']}/{c['n']} banned IPs have a recommended duration{took}"
    return f"Ban durations: {c['done']}/{c['n']} banned IPs (no valid answer, survival kept: {c['kept']}){took}"


def progress(log_path: Path | None) -> list[str]:
    """Progress of a run, from the known lines of its log (see PROGRESS_LINES and STEP_*)."""
    if log_path is None or not log_path.exists():
        return []
    shown: dict[str, str] = {}  # key -> line; keeps the order in which the keys first appear
    steps: dict[str, dict] = {}
    step = None
    with open(log_path, encoding="utf-8", errors="replace") as log:
        for raw in log:
            line = raw.strip()
            if m := STEP_HEADER.match(line):
                step = m["step"]
                steps[step] = {"n": int(m["n"]), "s": None, "ban": 0, "no_ban": 0, "no_answer": 0,
                               "k": None, "done": 0, "kept": 0}
                shown[step] = ""
                continue
            if step and (m := STEP_LINE.match(line)):
                c, rest = steps[step], m["rest"]
                if step == "Decision agent" and (d := DECIDED.match(rest)):
                    c["ban" if d["answer"] == "BAN" else "no_ban"] += 1
                elif step == "Decision agent" and NO_ANSWER.match(rest):
                    c["no_answer"] += 1
                elif step == "Survival model" and (d := SURVIVAL.match(rest)):
                    c["k"] = int(d["k"])
                elif step in ("Durations", "Review agent") and (d := REVIEWED.match(rest)):
                    c["done"] += 1
                    c["kept"] += bool(d["kept"])
                else:
                    continue
                c["s"] = float(m["s"])
                continue
            for pattern in PROGRESS_LINES:
                if m := pattern.match(line):
                    key = m["key"]
                    if key not in ("Decisions", "Last run saved"):
                        shown[key + ("" if "ran in" in line else " count")] = line
                    else:
                        shown[key] = line.split(" -> ")[0] if key == "Decisions" else key
                    step = None
                    break
    for name, c in steps.items():
        shown[name] = _step_text(name, c)
    return list(shown.values())


def status() -> PipelineStatus:
    with _lock:
        current = _status.model_copy()
        log_path = _log_path
    current.progress = progress(log_path)
    return current


def start(days: int) -> PipelineStatus | None:
    """Start a run in the background; None if one is already running."""
    global _status, _process, _log_path, _stop_requested
    with _lock:
        if _status.state == "running":
            return None
        run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        config.RUN_LOG_DIR.mkdir(parents=True, exist_ok=True)
        _log_path = config.RUN_LOG_DIR / f"pipeline_{run_id}.log"
        log = open(_log_path, "w", encoding="utf-8")
        _stop_requested = False
        try:
            _process = subprocess.Popen(command(days), cwd=config.ROOT, stdout=log, stderr=subprocess.STDOUT,
                                        env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"})
        except OSError as error:
            log.close()
            _process = None
            _status = PipelineStatus(state="failed", run_id=run_id, days=days, started_at=_now(),
                                     finished_at=_now(), message=f"Could not start ({type(error).__name__})")
            return _status.model_copy()
        _status = PipelineStatus(state="running", run_id=run_id, days=days, started_at=_now(),
                                 message=f"Output in {_log_path.name}")
        threading.Thread(target=_wait, args=(_process, log, run_id), daemon=True).start()
        return _status.model_copy()


def stop() -> PipelineStatus | None:
    """Stop the running pipeline (and the processes it started); None if nothing is running.
    The run does not reach its end, so last_run.json is not moved: the next run judges the same alerts."""
    global _stop_requested
    with _lock:
        if _status.state != "running" or _process is None:
            return None
        _stop_requested = True
        pid = _process.pid
    if os.name == "nt":  # the venv python.exe starts a child process: stop the whole tree
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)
    else:
        _process.terminate()
    return status()


def _wait(process: subprocess.Popen, log, run_id: str) -> None:
    code = process.wait()
    log.close()
    global _status
    with _lock:
        if _status.run_id != run_id:
            return
        if _stop_requested:
            state, message = "stopped", "Stopped from the web: last_run.json was not moved"
        elif code == 0:
            state, message = "done", _status.message
        else:
            state, message = "failed", f"Failed: see {_log_path.name if _log_path else 'the log'}"
        _status = _status.model_copy(update={"state": state, "finished_at": _now(), "exit_code": code,
                                             "message": message})
