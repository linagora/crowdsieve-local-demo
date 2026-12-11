"""After the aggregation: decision agent (ban or not) -> survival model (how long) -> review agent (final duration).

Needs .env (QWEN_*) and the trained survival model (data/survival_rsf.joblib).
LLM calls run WORKERS at a time (they mostly wait for the API). Progress shows #k, never the IP.
"""

import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from nodes.DecisionAgent.decision_agent import decide
from nodes.MLmodels.timeModels.survival.run import run as run_survival
from nodes.ReviewAgent.review_agent import connect, review

BATCH = 5    # IPs per decision-agent call: more makes one call slow (time out)
WORKERS = 4  # LLM calls at the same time: lower it if the API refuses (429)


def parallel(fn, items):
    """fn(item) for each item, WORKERS at a time; yields the results as they come."""
    with ThreadPoolExecutor(WORKERS) as pool:
        for future in as_completed([pool.submit(fn, item) for item in items]):
            yield future.result()


def log(t0: float, text: str) -> None:
    """A progress line, with the seconds since t0 (start of the step)."""
    print(f"  [{time.perf_counter() - t0:6.1f} s] {text}", flush=True)


def judge(period: tuple, to_decide: list[dict], notes: dict) -> list[dict]:
    """One decision per IP the agent answered for; the banned ones also get ban_hours."""
    n = len(to_decide)
    label = {item["ip"]: f"#{k + 1}/{n}" for k, item in enumerate(to_decide)}
    batches = [{"models": notes, "ips": to_decide[i:i + BATCH]} for i in range(0, n, BATCH)]

    print(f"Decision agent: {n} IPs in {len(batches)} calls", flush=True)
    t0 = time.perf_counter()
    decisions = {}
    for answer in parallel(decide, batches):
        for d in answer:
            if d["ip"] not in decisions:
                decisions[d["ip"]] = d
                log(t0, f"{label[d['ip']]:>7} {'BAN' if d['ban'] else 'no ban':6} "
                        f"(confidence {d.get('confidence')})")
    for ip in (ip for ip in label if ip not in decisions):
        log(t0, f"{label[ip]:>7} no valid answer: not banned")

    banned = [d for d in decisions.values() if d["ban"]]
    if not banned:
        return list(decisions.values())
    print(f"Survival model: {len(banned)} banned IPs", flush=True)
    t0 = time.perf_counter()
    survival = {r["ip"]: r for r in run_survival(*period, ips=[d["ip"] for d in banned])}
    log(t0, f"{len(survival)}/{len(banned)} have a recommended duration")
    opinions = {item["ip"]: item for item in to_decide}
    client, model = connect()

    def finish(d: dict) -> dict:
        """Recommended duration (survival) -> final duration (review agent), for one banned IP."""
        s = survival.get(d["ip"])
        r = review(d["ip"], client, model, s, opinions.get(d["ip"]))
        d.update(recommended_ban_hours=s["evidence"]["recommended_ban_hours"] if s else None,
                 ban_hours=r["ban_hours"], reviewed=r["reviewed"], duration_reason=r["reason"])
        return d

    print(f"Review agent: {len(banned)} IPs", flush=True)
    t0 = time.perf_counter()
    for d in parallel(finish, banned):
        log(t0, f"{label[d['ip']]:>7} survival {d['recommended_ban_hours']} h -> ban {d['ban_hours']} h"
                f"{'' if d['reviewed'] else ' (not reviewed: survival kept)'}")
    return list(decisions.values())
