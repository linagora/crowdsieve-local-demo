"""Shapes of the JSON API. FastAPI turns them into the OpenAPI spec (/docs, /openapi.json)."""

from typing import Any, Literal

from pydantic import BaseModel, Field

Status = Literal["ban", "no_ban", "not_judged"]


class ModelNote(BaseModel):
    """What one model's flag means and what it looked at in this run."""
    flag_meaning: str | None = None
    scope: str | None = None
    ips_checked: int = 0
    ips_flagged: int = 0
    data_period: dict[str, str | None] | None = None


class RunCounts(BaseModel):
    ips_aggregated: int = Field(0, description="IPs seen by at least one model")
    ips_flagged: int = Field(0, description="IPs flagged by at least one model")
    judged: int = Field(0, description="IPs the decision agent judged")
    ban: int = 0
    no_ban: int = 0


class RunInfo(BaseModel):
    processed_until: str | None = Field(None, description="End of the data of the last run (last_run.json)")
    files: dict[str, bool] = Field(description="Which result files were found")
    models: dict[str, ModelNote]
    counts: RunCounts


class CrowdSecDecision(BaseModel):
    """A decision in CrowdSec's shape."""
    type: Literal["ban", "captcha"] = "ban"
    scope: Literal["Ip", "Range"] = "Ip"
    value: str
    duration: str = Field(description='e.g. "12h"')


class AgentDecision(BaseModel):
    """Answer of the decision agent for one IP."""
    ban: bool
    already_banned: bool | None = None
    confidence: float | None = None
    reason: str | None = None


class BanDuration(BaseModel):
    hours: int = Field(description="Duration used in the proposal")
    # field names kept from the separate review agent, so that the API does not change
    source: Literal["review", "survival", "default"] = Field(
        description="review: set by the agent from the survival duration; survival: the survival duration "
                    "kept; default: no survival duration")
    recommended_hours: int | None = Field(None, description="Proposed by the survival model (RSF)")
    reviewed: bool | None = Field(None, description="False: no valid answer from the agent on the duration")
    review_reason: str | None = Field(None, description="The agent's reason for the duration")


class ModelResult(BaseModel):
    flag: bool | None = None
    summary: str | None = None
    data_period: dict[str, str | None] | None = None
    evidence: dict[str, Any] | None = None


class IpSummary(BaseModel):
    ip: str
    status: Status
    duration: str | None = None
    confidence: float | None = None
    n_flags: int = 0
    flagged_by: list[str] = []


class IpList(BaseModel):
    total: int
    items: list[IpSummary]


class IpDetail(BaseModel):
    ip: str
    status: Status
    proposal: CrowdSecDecision | None = Field(None, description="Set only when the agent proposes a ban")
    decision: AgentDecision | None = None
    duration: BanDuration | None = None
    n_flags: int = 0
    models: dict[str, ModelResult | None] = Field(description="Every model of the run; null: not checked")
    models_not_checked: list[str] = []


class BanRequest(BaseModel):
    """Body of CrowdSieve's POST /api/decisions/ban."""
    server: str
    ip: str
    duration: str
    reason: str = Field(max_length=500)
    type: Literal["ban", "captcha"] = "ban"


class BanPreview(BaseModel):
    enabled: bool = Field(description="False in the demo: nothing is sent")
    target: str
    request: BanRequest


class PipelineRequest(BaseModel):
    days: int = Field(30, ge=1, le=365, description="Use the last N days of data before the last alert")


class PipelineStatus(BaseModel):
    """State of the pipeline run started from the web (one at a time). Only state and exit code:
    the output of the run stays in its log file, as it may hold data values."""
    state: Literal["idle", "running", "done", "failed", "stopped"]
    run_id: str | None = None
    days: int | None = None
    started_at: str | None = None
    finished_at: str | None = None
    exit_code: int | None = None
    message: str | None = None
    progress: list[str] = Field([], description="Known progress lines of the run (counts only)")


class BanResult(BaseModel):
    sent: bool
    status_code: int | None = None
    message: str
