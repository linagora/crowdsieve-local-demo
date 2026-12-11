"""Send an approved ban to CrowdSieve (POST /api/decisions/ban), which forwards it to the CrowdSec server.

Off unless WEB_ENABLE_BAN=true: the demo CrowdSieve has no LAPI server, so it could not apply it.
"""

import httpx

from . import config
from .schemas import BanPreview, BanRequest, BanResult, IpDetail

REASON_PREFIX = "[AI] "  # so that these bans can be told apart from manual ones in the dashboard
MAX_REASON = 500         # limit of the CrowdSieve API


def ban_request(d: IpDetail) -> BanRequest | None:
    """The body CrowdSieve expects, for an IP the agent proposes to ban; None otherwise."""
    if d.proposal is None:
        return None
    reasons = [d.decision.reason if d.decision else None, d.duration.review_reason if d.duration else None]
    reason = REASON_PREFIX + " | ".join(r for r in reasons if r)
    return BanRequest(server=config.CROWDSIEVE_SERVER, ip=d.ip, duration=d.proposal.duration,
                      reason=reason[:MAX_REASON], type=d.proposal.type)


def preview(d: IpDetail) -> BanPreview | None:
    request = ban_request(d)
    if request is None:
        return None
    return BanPreview(enabled=config.ENABLE_BAN, target=f"{config.CROWDSIEVE_API_URL}/api/decisions/ban",
                      request=request)


def send(d: IpDetail) -> BanResult:
    request = ban_request(d)
    if request is None:
        return BanResult(sent=False, message="No ban is proposed for this IP")
    if not config.ENABLE_BAN:
        return BanResult(sent=False, message="Sending is disabled (WEB_ENABLE_BAN is not true)")
    if not request.server:
        return BanResult(sent=False, message="CROWDSIEVE_SERVER is not set")
    try:
        response = httpx.post(f"{config.CROWDSIEVE_API_URL}/api/decisions/ban",
                              json=request.model_dump(), headers={"X-API-Key": config.CROWDSIEVE_API_KEY},
                              timeout=15.0)
    except httpx.HTTPError as error:
        return BanResult(sent=False, message=f"CrowdSieve unreachable ({type(error).__name__})")
    ok = response.is_success
    return BanResult(sent=ok, status_code=response.status_code,
                     message="Sent to CrowdSieve" if ok else "Refused by CrowdSieve")
