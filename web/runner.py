"""Run the pipeline from the web: a separate process (not an import), one run at a time.

A separate process keeps the models' memory and errors out of the web server, and the command can be
swapped for the final main (WEB_PIPELINE_CMD) without changing the web code. The run writes its result
files, which the pages read as usual. The state is kept in memory: it is lost if the server restarts.

Progress: only the lines of the log that match a known pattern of main_min.py / ban.py (counts) are
shown. Anything else (e.g. an error, which may hold data values) stays in the log file.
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

# (kind, pattern): the last line of each kind is shown, in the order the kinds first appear
PROGRESS_PATTERNS = [
    ("model", re.compile(r"^(grouping|indiv|time)\s+\d+ IPs,\s+\d+ flagged$")),
    ("aggregated", re.compile(r"^Aggregated: \d+ IPs; flagged by k models: [\d:, ]*$")),
    ("new", re.compile(r"^(New alerts since [\d\-T:.Z+ ]+: \d+, from \d+ IPs|No last run: every flagged IP is judged)$")),
    ("to_judge", re.compile(r"^IPs to judge: \d+$")),
    ("decision", re.compile(r"^decision agent: \d+/\d+ IPs$")),
    ("survival", re.compile(r"^survival: \d+/\d+ banned IPs have a recommended duration$")),
    ("review", re.compile(r"^review agent: \d+/\d+$")),
    ("decisions", re.compile(r"^Decisions: \d+ of \d+ IPs, banned: \d+")),
    ("saved", re.compile(r"^Last run saved")),
]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def command(days: int) -> list[str]:
    """The command line, placeholders filled in after splitting (so Windows paths stay whole)."""
    values = {"python": sys.executable, "days": str(days), "results_dir": config.RESULTS_DIR.as_posix()}
    return [part.format(**values) for part in shlex.split(config.PIPELINE_CMD)]


def progress(log_path: Path | None) -> list[str]:
    """Known progress lines of a run's log (see PROGRESS_PATTERNS)."""
    if log_path is None or not log_path.exists():
        return []
    shown: dict[str, str] = {}
    with open(log_path, encoding="utf-8", errors="replace") as log:
        for raw in log:
            line = raw.strip()
            for kind, pattern in PROGRESS_PATTERNS:
                if pattern.match(line):
                    key = line.split()[0] if kind == "model" else kind  # one line per model
                    # no file path on screen
                    shown[key] = "Last run saved" if kind == "saved" else line.split(" -> ")[0]
                    break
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
