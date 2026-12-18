
import os
import json

from openai import OpenAI
from dotenv import load_dotenv
from openai import APIConnectionError, AuthenticationError, APIStatusError
from pathlib import Path

load_dotenv(Path(__file__).resolve().parents[2] / ".env")  
API_KEY = os.getenv("QWEN_API_KEY")
BASE_URL = os.getenv("QWEN_BASE_URL")
MODEL = os.getenv("QWEN_MODEL")

if not API_KEY or not BASE_URL or not MODEL:
    raise ValueError("Configuration Qwen incomplète dans le fichier .env")

client = OpenAI(api_key=API_KEY,base_url=BASE_URL,timeout=30.0)

PROMPT = """
You are an IP security decision engine.

Your task is to decide whether each IP should be banned based on the provided JSON.

IMPORTANT - UNDERSTANDING FLAGS:

Each model returns a "flag" (boolean):
- flag=true: The ML model detected the specific suspicious pattern it was designed to identify.
- flag=false: The model did not detect that pattern.
- A flag is NOT a ban decision. It is only a detection signal.
- Different models detect different behaviours, so their flags must be interpreted separately.

MODELS:
- grouping: flag=true means the IP's /24 subnet is statistically unusual compared with other subnets. It does not prove the individual IP is malicious.
- indiv: flag=true means the predicted probability of the IP returning within 7 days after its ban expires exceeds the model threshold.
- time: flag=true means the IP exhibits low-and-slow behaviour (score >= 0.7).

DECISION RULES:
- Analyze every IP independently.
- Consider all available flags, evidence and summaries.
- Multiple independent suspicious signals increase confidence.
- Never ban based only on a subnet or ASN anomaly.
- Consider repeated activity, machines targeted and previous bans.
- models_not_checked means the model did not evaluate the IP. It is NOT equivalent to flag=false.
- Never invent missing evidence.
- Check whether the IP is already banned.
- Be conservative and avoid false positives.

Set ban=true only when the available evidence sufficiently justifies a ban.
Otherwise, set ban=false.

OUTPUT:
Return ONLY valid JSON:

{
  "decisions": [
    {
      "ip": "IP_ADDRESS",
      "ban": false,
      "already_banned": false,
      "confidence": 0.0,
      "reason": "Short explanation"
    }
  ]
}

RULES:
- Return exactly one decision per input IP.
- Preserve all IP addresses.
- ban and already_banned must be booleans.
- confidence must be between 0.0 and 1.0.
- Keep reasons short.
- No Markdown or text outside the JSON.
"""


def health_check():
    try:
        response = client.chat.completions.create(
            model=MODEL,
            messages=[
                {"role": "user", "content": "Réponds uniquement OK."}
            ],
            max_tokens=5,
            temperature=0
        )
        return {
            "status": "healthy",
            "model": MODEL,
            "message": response.choices[0].message.content
        }

    except AuthenticationError:
        return {
            "status": "unhealthy",
            "error": "Clé API invalide"
        }

    except APIConnectionError:
        return {
            "status": "unhealthy",
            "error": "API inaccessible"
        }

    except APIStatusError as e:
        return {
            "status": "unhealthy",
            "error": f"Erreur API : {e.status_code}"
        }

    except Exception as e:
        return {
            "status": "unhealthy",
            "error": str(e)
        }


def analyser_json(chemin_json):
    with open(chemin_json, "r", encoding="utf-8") as file:
        data = json.load(file)

    response = client.chat.completions.create(
        model=MODEL,
        messages=[
            {"role": "system", "content": PROMPT},
            {
                "role": "user",
                "content": json.dumps(data, ensure_ascii=False)
            }
        ],
        temperature=0
    )

    return response.choices[0].message.content


BAN_OPTIONS_H = [4, 6, 8, 12, 18, 24, 36, 48, 72, 120, 168]
MAX_STEPS_UP = 2  # the duration can go at most 2 options above the survival model's (e.g. 36 h -> 72 h)

# Second prompt, in the same conversation: the model remembers the evidence and its own decisions
DURATION_PROMPT = f"""
The decision to ban the IPs below has already been made. Your only task is to set how long each ban lasts.

INPUT:
- recommended_ban_hours: the duration proposed by a survival model (Random Survival Forest).
- survival_model: its explanation. The model predicts when the IP will come back after its last
  visit; the longer the IP is likely to keep coming back, the longer the proposed ban.
- survival_evidence: its numbers.
- The other models' results are the ones you already saw for these IPs.

DURATION RULES:
- Start from recommended_ban_hours.
- Keep it when the other models are consistent with it.
- Lengthen it only when several independent signals show a persistent attacker
  (e.g. time and grouping flags, a coordinated campaign). The indiv flag is not independent:
  like the survival model, it predicts the IP's return.
- Confirm it or shorten it when the other models give little support.
- If you're shortening or lengthening the duration, offer your proof: cite the model and the
  evidence value that justify it.
- Favor shorter bans if the IP is likely to be a customer.
- If the survival model kept the ban short because the IP may be a customer, never lengthen it.
- Mostly login-portal (LemonLDAP) failures may be a customer mistyping a password: be careful.
- Never invent missing evidence.

OUTPUT:
Return ONLY valid JSON:
{{"durations": [{{"ip": "IP_ADDRESS", "ban_hours": 12, "reason": "Short explanation"}}]}}

RULES:
- Exactly one duration per IP below.
- ban_hours must be one of {BAN_OPTIONS_H}.
- Keep the reason from 40 to 80 words.
- No Markdown or text outside the JSON.
"""


def ask(messages: list) -> tuple[dict | None, list]:
    """One call on the conversation. Returns the answer (None if not JSON) and the conversation with it."""
    response = client.with_options(timeout=180.0).chat.completions.create(  # a batch takes longer than 30 s
        model=MODEL, messages=messages, temperature=0)
    content = response.choices[0].message.content or ""
    messages = messages + [{"role": "assistant", "content": content}]
    try:
        return json.loads(content.strip().removeprefix("```json").strip("`")), messages
    except json.JSONDecodeError:
        return None, messages


def decide(data: dict) -> tuple[list[dict], list]:
    """First prompt, for a batch: data = {"models": ..., "ips": [...]}, as in aggregated.json.
    Returns the valid decisions (an IP without one is not banned) and the conversation."""
    answer, messages = ask([{"role": "system", "content": PROMPT},
                            {"role": "user", "content": json.dumps(data, ensure_ascii=False)}])
    asked = {item["ip"] for item in data["ips"]}
    decisions = answer.get("decisions", []) if isinstance(answer, dict) else []
    return [d for d in decisions if isinstance(d, dict) and d.get("ip") in asked
            and type(d.get("ban")) is bool], messages


def durations(messages: list, survival: dict) -> dict:
    """Second prompt, same conversation. survival: {banned ip: its survival record}.
    Returns {ip: (ban_hours, reason, reviewed)}; an invalid answer keeps the survival duration."""
    cases = [{"ip": ip, "recommended_ban_hours": s["evidence"]["recommended_ban_hours"],
              "survival_model": s["summary"], "survival_evidence": s["evidence"]} for ip, s in survival.items()]
    answer, _ = ask(messages + [{"role": "user", "content": DURATION_PROMPT + "\n" + json.dumps(cases)}])
    answered = answer.get("durations", []) if isinstance(answer, dict) else []
    given = {d.get("ip"): d for d in answered if isinstance(d, dict)}  # {ip: the model's answer for it}

    result = {}
    for c in cases:
        rec, d = c["recommended_ban_hours"], given.get(c["ip"], {})
        if type(d.get("ban_hours")) is not int:
            result[c["ip"]] = (rec, "No valid answer: the survival duration is kept.", False)
            continue
        top = BAN_OPTIONS_H[min(BAN_OPTIONS_H.index(rec) + MAX_STEPS_UP, len(BAN_OPTIONS_H) - 1)]
        hours = max((h for h in BAN_OPTIONS_H if h <= min(d["ban_hours"], top)), default=BAN_OPTIONS_H[0])
        result[c["ip"]] = (hours, str(d.get("reason", ""))[:600], True)
    return result


if __name__ == "__main__":

    # Vérification API
    health = health_check()
    print("HEALTH CHECK :", health)

    if health["status"] == "healthy":
        resultat = analyser_json("data.json")
        print("RÉSULTAT :", resultat)
    else:
        print("Analyse annulée : API indisponible.")

