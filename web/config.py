"""Settings, from environment variables (or the .env file at the repository root)."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_dotenv(path: Path) -> None:
    """Minimal .env reader (KEY=VALUE lines); variables already set in the environment win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))


_load_dotenv(ROOT / ".env")


def _path(name: str, default: Path) -> Path:
    value = os.getenv(name)
    return Path(value) if value else default


# Pipeline results (read only). Real data: the folder is under data/, never committed.
RESULTS_DIR = _path("WEB_RESULTS_DIR", ROOT / "data" / "ml" / "main")
# All written by system/main_min.py (decisions.json: through system/ban.py)
AGGREGATED_FILE = RESULTS_DIR / "aggregated.json"
DECISIONS_FILE = RESULTS_DIR / "decisions.json"
LAST_RUN_FILE = RESULTS_DIR / "last_run.json"

# CrowdSieve API, to send an approved ban (POST /api/decisions/ban)
CROWDSIEVE_API_URL = os.getenv("CROWDSIEVE_API_URL", "http://127.0.0.1:8080")
CROWDSIEVE_API_KEY = os.getenv("CROWDSIEVE_API_KEY") or os.getenv("DASHBOARD_API_KEY") or "crowdsieve-demo"
CROWDSIEVE_SERVER = os.getenv("CROWDSIEVE_SERVER", "")  # name of a LAPI server configured in CrowdSieve
# Off by default: the demo CrowdSieve has no LAPI server (crowdsieve.yaml: lapi_servers: [])
ENABLE_BAN = os.getenv("WEB_ENABLE_BAN", "false").lower() in ("1", "true", "yes")

# Used when neither the review nor the survival model gives a duration (CrowdSec's default ban)
DEFAULT_BAN_HOURS = 4

# Pipeline run from the page (POST /api/runs): a separate process, one at a time.
# Placeholders: {python} this interpreter, {days} the chosen number of days, {results_dir} RESULTS_DIR.
# Change it to the final main once it exists.
PIPELINE_CMD = os.getenv(
    "WEB_PIPELINE_CMD",
    "{python} system/main_min.py --days {days} --out {results_dir} --state {results_dir}/last_run.json")
DAYS_OPTIONS = [1, 3, 7, 14, 30, 60]  # offered on the page; the API takes any value in 1..MAX_DAYS
DEFAULT_DAYS = 30
MAX_DAYS = 365
# Output of the runs (may hold data values, e.g. in an error): file only, never shown on the page
RUN_LOG_DIR = _path("WEB_RUN_LOG_DIR", ROOT / "data" / "ml" / "web")
