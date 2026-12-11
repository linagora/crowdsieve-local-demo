"""CrowdSieve AI decisions: JSON API and demo pages on top of the pipeline results.

Run (from the repository root, venv activated):
    uvicorn web.app:app --host 127.0.0.1 --port 8000 --no-access-log
Then: pages on http://127.0.0.1:8000/, API spec on http://127.0.0.1:8000/docs
"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from . import api, pages

app = FastAPI(
    title="CrowdSieve AI decisions",
    description="Ban proposals of the behavioural analysis pipeline, with the reasons of the agents and "
                "the results of each model. Read only, except POST /api/ips/{ip}/ban (off by default).",
    version="0.1.0",
)
app.include_router(api.router) # set JSON API
app.include_router(pages.router) # set HTML
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static") # set static files(CSS and JS)
