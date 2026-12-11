"""JSON API: what another front end (e.g. the CrowdSieve dashboard) would call."""

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse

from . import config, crowdsieve_client, results, runner
from .schemas import (BanPreview, BanResult, IpDetail, IpList, PipelineRequest, PipelineStatus, RunInfo,
                      Status)

router = APIRouter(prefix="/api")


def _detail(ip: str) -> IpDetail:
    key = results.normalize_ip(ip)
    d = results.detail(key, results.load()) if key else None
    if d is None:
        raise HTTPException(404, "IP not in the results")
    return d


@router.get("/health")
def health() -> dict:
    return {"status": "ok", "results_found": config.AGGREGATED_FILE.exists() or config.DECISIONS_FILE.exists(),
            "ban_enabled": config.ENABLE_BAN}


@router.get("/run", response_model=RunInfo)
def run() -> RunInfo:
    """The last pipeline run: data period, models and counts."""
    return results.run_info(results.load())


@router.post("/runs", response_model=PipelineStatus, status_code=202)
def start_run(body: PipelineRequest) -> PipelineStatus:
    """Start the pipeline on the last `days` days, in the background. 409 if a run is going on."""
    started = runner.start(body.days)
    if started is None:
        raise HTTPException(409, "A pipeline run is already going on")
    return started


@router.get("/runs/current", response_model=PipelineStatus)
def current_run() -> PipelineStatus:
    """State and progress (counts) of the last run started from the web (idle if none since the server started)."""
    return runner.status()


@router.post("/runs/current/stop", response_model=PipelineStatus)
def stop_run() -> PipelineStatus:
    """Stop the running pipeline. last_run.json is not moved: the next run judges the same alerts.
    409 if nothing is running."""
    stopped = runner.stop()
    if stopped is None:
        raise HTTPException(409, "No pipeline run is going on")
    return stopped


@router.get("/decisions", response_model=IpList)
def decisions(status: Status | None = None, model: str | None = None,
              limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0)) -> IpList:
    """IPs judged by the agent (or flagged by a model when there is no decision yet): bans first."""
    items = results.summaries(results.load(), status, model)
    return IpList(total=len(items), items=items[offset:offset + limit])


@router.get("/ips/{ip}", response_model=IpDetail)
def ip_detail(ip: str) -> IpDetail:
    """Everything about one IP: proposal, the agents' reasons, each model's result."""
    return _detail(ip)


@router.get("/ips/{ip}/crowdsec", response_model=BanPreview | None)
def ip_crowdsec(ip: str) -> BanPreview | None:
    """What would be sent to CrowdSieve for this IP (null if no ban is proposed). Sends nothing."""
    return crowdsieve_client.preview(_detail(ip))


@router.post("/ips/{ip}/ban", response_model=BanResult)
def ip_ban(ip: str):
    """Send the proposed ban to CrowdSieve. 403 while sending is disabled (demo)."""
    result = crowdsieve_client.send(_detail(ip))
    if not config.ENABLE_BAN:
        return JSONResponse(result.model_dump(), status_code=403)
    return result
