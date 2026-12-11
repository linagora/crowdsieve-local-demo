"""HTML pages for the demo, built on the same functions as the JSON API."""

import json
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.templating import Jinja2Templates

from . import config, crowdsieve_client, results, runner

router = APIRouter(include_in_schema=False)
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
templates.env.filters["pretty"] = lambda value: json.dumps(value, ensure_ascii=False, indent=2)

PAGE_SIZE = 100


@router.get("/")
def index(request: Request, status: str = "", model: str = "", page: int = 1):
    r = results.load()
    items = results.summaries(r, status or None, model or None)
    page = max(page, 1)
    return templates.TemplateResponse(request, "index.html", {
        "run": results.run_info(r),
        "items": items[(page - 1) * PAGE_SIZE:page * PAGE_SIZE],
        "total": len(items), "page": page, "pages": max(1, -(-len(items) // PAGE_SIZE)),
        "status": status, "model": model,
        "pipeline": runner.status(), "days_options": config.DAYS_OPTIONS, "default_days": config.DEFAULT_DAYS,
    })


def _detail_page(request: Request, ip: str, ban_result=None):
    key = results.normalize_ip(ip)
    r = results.load()
    d = results.detail(key, r) if key else None
    if d is None:
        raise HTTPException(404, "IP not in the results")
    return templates.TemplateResponse(request, "ip.html", {
        "d": d, "notes": results.run_info(r).models, "preview": crowdsieve_client.preview(d),
        "ban_enabled": config.ENABLE_BAN, "ban_result": ban_result,
    })


@router.get("/ips/{ip}")
def ip_page(request: Request, ip: str):
    return _detail_page(request, ip)


@router.post("/ips/{ip}/ban")
def ip_ban(request: Request, ip: str):
    key = results.normalize_ip(ip)
    d = results.detail(key, results.load()) if key else None
    if d is None:
        raise HTTPException(404, "IP not in the results")
    return _detail_page(request, ip, crowdsieve_client.send(d))
