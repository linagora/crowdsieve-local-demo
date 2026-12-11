"""After the aggregation: decision agent (ban or not) -> survival model (how long) -> review agent (final duration).

Needs .env (QWEN_*) and the trained survival model (data/survival_rsf.joblib).
"""

from nodes.DecisionAgent.decision_agent import decide
from nodes.MLmodels.timeModels.survival.run import run as run_survival
from nodes.ReviewAgent.review_agent import connect, review

BATCH = 5  # IPs per decision-agent call: more makes one call slow (time out)


def judge(period: tuple, to_decide: list[dict], notes: dict) -> list[dict]:
    """One decision per IP the agent answered for; the banned ones also get ban_hours."""
    decisions = []
    for i in range(0, len(to_decide), BATCH):
        decisions += decide({"models": notes, "ips": to_decide[i:i + BATCH]})
        print(f"  decision agent: {min(i + BATCH, len(to_decide))}/{len(to_decide)} IPs", flush=True)

    banned = [d["ip"] for d in decisions if d["ban"]]
    if not banned:
        return decisions
    survival = {r["ip"]: r for r in run_survival(*period, ips=banned)}  # recommended duration
    print(f"  survival: {len(survival)}/{len(banned)} banned IPs have a recommended duration", flush=True)
    opinions = {item["ip"]: item for item in to_decide}                 # what the models found
    client, model = connect()
    for k, d in enumerate(d for d in decisions if d["ban"]):
        s = survival.get(d["ip"])
        r = review(d["ip"], client, model, s, opinions.get(d["ip"]))
        d.update(recommended_ban_hours=s["evidence"]["recommended_ban_hours"] if s else None,
                 ban_hours=r["ban_hours"], reviewed=r["reviewed"], duration_reason=r["reason"])
        print(f"  review agent: {k + 1}/{len(banned)}", flush=True)
    return decisions
