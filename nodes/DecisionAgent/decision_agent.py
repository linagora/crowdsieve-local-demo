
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


def decide(data: dict) -> list[dict]:
    """One call for a batch: data = {"models": ..., "ips": [...]}, as in aggregated.json.
    Returns only valid decisions about the IPs asked; an IP without one is not banned."""
    response = client.with_options(timeout=180.0).chat.completions.create(  # a batch takes longer than 30 s
        model=MODEL,
        messages=[{"role": "system", "content": PROMPT},
                  {"role": "user", "content": json.dumps(data, ensure_ascii=False)}],
        temperature=0
    )
    text =(response.choices[0].message.content or "").strip().removeprefix("```json").strip("`")
    try:
        answer = json.loads(text)["decisions"]
    except (json.JSONDecodeError, TypeError, KeyError):
        return []
    asked = {item["ip"] for item in data["ips"]}
    return [d for d in answer if isinstance(d, dict) and d.get("ip") in asked and type(d.get("ban")) is bool]


if __name__ == "__main__":

    # Vérification API
    health = health_check()
    print("HEALTH CHECK :", health)

    if health["status"] == "healthy":
        resultat = analyser_json("data.json")
        print("RÉSULTAT :", resultat)
    else:
        print("Analyse annulée : API indisponible.")

