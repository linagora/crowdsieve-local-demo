"""Review agent: second opinion on the ban duration recommended by the survival model (RSF), for one IP.

Usage (from root):
    python -m nodes.ReviewAgent.review_agent --ip 1XX.XX.XX.XX
"""

import argparse
import json
import os
from pathlib import Path

from dotenv import load_dotenv
from openai import APIError, OpenAI

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env") 

BAN_OPTIONS_H = [4, 6, 8, 12, 18, 24, 36, 48, 72, 120, 168]  
DEFAULT_BAN_H = 4
SURVIVAL_FILE = ROOT / "data" / "ban_duration.json"      
AGGREGATION_FILE = ROOT / "data" / "ml" / "main" / "aggregated.json"  # written by system/main_min.py

PROMPT = f"""
You are an IP ban duration reviewer.

The decision to ban this IP has already been made. Your only task is to set how long the ban lasts.

INPUT:
- recommended_ban_hours: the duration proposed by a survival model (Random Survival Forest).
- survival_model: its explanation. The model predicts when the IP will come back after its last
  visit; the longer the IP is likely to keep coming back, the longer the proposed ban.
- other_models.results: what the other models found about the IP, each with a flag, a summary and evidence.
- other_models.models_not_checked: the models that did not evaluate the IP.

IMPORTANT - UNDERSTANDING FLAGS:
- flag=true: the model detected the specific pattern it was designed to identify.
- flag=false: it did not detect that pattern. It does NOT mean the IP is harmless.
- A model in models_not_checked did not evaluate the IP. It is NOT equivalent to flag=false.

MODELS:
- grouping: flag=true means the IP's /24 subnet is unusual. It does not prove the IP itself is malicious.
- indiv: flag=true means the IP is likely to come back within 7 days after its ban expires.
- time: flag=true means low-and-slow behaviour (present for weeks, on many machines, quiet visits).

DURATION RULES:
- Start from recommended_ban_hours.
- Keep it when the other models are consistent with it.
- Lengthen it only when several independent signals show a persistent attacker
  (e.g. time and indiv flags, a coordinated campaign).
- Confirm it or shorten it when the other models give little support.
- If you're shortening or lengthening the duration, offer your proof.
- Favor shorter bans if the IP is likely to be a customer.
- Mostly login-portal (LemonLDAP) failures may be a customer mistyping a password: be careful.
- Never invent missing evidence.

OUTPUT:
Return ONLY valid JSON:

{{
  "ban_hours": 12,
  "reason": "Short explanation"
}}

RULES:
- ban_hours must be one of {BAN_OPTIONS_H}.
- Keep the reason from 40 to 80 words.
- No Markdown or text outside the JSON.
"""

SCHEMA = {
    "type": "object",
    "properties": {"ban_hours": {"type": "integer"}, "reason": {"type": "string"}},
    "required": ["ban_hours", "reason"],
    "additionalProperties": False,
}


def load_survival(path: Path) -> dict:
    """The survival model's output (a list of per-IP records) as {ip: record}; empty if missing."""
    if not path.exists():
        return {}
    return {r["ip"]: r for r in json.loads(path.read_text(encoding="utf-8"))}


def load_aggregated(path: Path) -> dict:
    """The aggregator's output ({"models": ..., "ips": [...]}) as {ip: entry}; empty if missing."""
    if not path.exists():
        return {}
    return {entry["ip"]: entry for entry in json.loads(path.read_text(encoding="utf-8"))["ips"]}


def case(ip: str, survival: dict | None, opinions: dict | None) -> dict:
    """What the LLM sees about the IP. opinions: the aggregator's entry for it."""
    return {"ip": ip,
            "recommended_ban_hours": survival["evidence"]["recommended_ban_hours"] if survival else DEFAULT_BAN_H,
            "survival_model": survival["summary"] if survival else "No prediction for this IP.",
            "other_models": ({"results": opinions["results"], "models_not_checked": opinions["models_not_checked"]}
                             if opinions else "No opinion from the other models.")}


def ask(client: OpenAI, model: str, c: dict) -> dict | None:
    """One LLM call. Returns the answer, or None if it is not valid JSON."""
    response = client.chat.completions.create(
        model=model,
        temperature=0,
        messages=[{"role": "system", "content": PROMPT},
                  {"role": "user", "content": json.dumps(c, ensure_ascii=False)}],
        response_format={"type": "json_schema",
                         "json_schema": {"name": "review", "strict": True, "schema": SCHEMA}},
    )
    try:
        return json.loads(response.choices[0].message.content)
    except (json.JSONDecodeError, TypeError):
        return None


def validate(c: dict, answer: dict | None) -> dict:
    """Never trust the LLM blindly: an invalid answer keeps the recommendation, any other is
    rounded down to an allowed duration (so it can never exceed the longest one)."""
    hours = answer.get("ban_hours") if isinstance(answer, dict) else None
    if type(hours) is not int:
        return {"ip": c["ip"], "ban_hours": c["recommended_ban_hours"], "reviewed": False,
                "reason": "No valid review from the LLM: the recommended duration is kept."}
    hours = max((h for h in BAN_OPTIONS_H if h <= hours), default=DEFAULT_BAN_H)
    return {"ip": c["ip"], "ban_hours": hours, "reviewed": True, "reason": str(answer.get("reason", ""))[:600]}


def review(ip: str, client: OpenAI, model: str, survival: dict | None, opinions: dict | None) -> dict:
    """Final ban duration for one IP: {ip, ban_hours, reviewed, reason}."""
    c = case(ip, survival, opinions)
    try:
        answer = ask(client, model, c)
    except APIError:  # connection, authentication, server error...
        answer = None
    return validate(c, answer)


def connect() -> tuple[OpenAI, str]:
    """The LLM client and model name, from .env."""
    config = {name: os.getenv(name) for name in ("QWEN_API_KEY", "QWEN_BASE_URL", "QWEN_MODEL")}
    if not all(config.values()):
        raise SystemExit(f"Missing in {ROOT / '.env'}: {[n for n, v in config.items() if not v]}")
    return OpenAI(api_key=config["QWEN_API_KEY"], base_url=config["QWEN_BASE_URL"], timeout=60.0), config["QWEN_MODEL"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ip", required=True, help="the banned IP whose duration to review")
    args = parser.parse_args()

    client, model = connect()
    survival = load_survival(SURVIVAL_FILE).get(args.ip)
    opinions = load_aggregated(AGGREGATION_FILE).get(args.ip)
    print(json.dumps(review(args.ip, client, model, survival, opinions), indent=2))


if __name__ == "__main__":
    main()
