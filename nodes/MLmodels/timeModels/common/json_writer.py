"""Writes model outputs in the format expected by the aggregator: a JSON array, one object per IP."""

import json
from pathlib import Path


def data_period(coverage: list) -> dict:
    """Time range of the data used, in UTC."""
    utc = "%Y-%m-%dT%H:%M:%SZ"
    return {"from": coverage[0][0].strftime(utc), "to": coverage[-1][1].strftime(utc)}


def to_json(records: list) -> str:
    return json.dumps(records, indent=2, default=lambda x: x.item())  # .item(): numpy number -> Python


def write_json(records: list, output: Path) -> None:
    output.write_text(to_json(records))
