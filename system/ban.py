"""After the aggregation: decision agent, one conversation per batch of IPs:
prompt 1: ban or not -> survival model: recommended duration -> prompt 2 (same conversation): final duration.

Needs .env (QWEN_*) and the trained survival model (data/survival_rsf.joblib).
LLM calls run WORKERS at a time (they mostly wait for the API). Progress shows #k, never the IP.
"""

import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from nodes.DecisionAgent.decision_agent import decide, durations
from nodes.MLmodels.timeModels.survival.run import run as run_survival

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

    print(f"Decision agent: {n} IPs in {len(batches)} conversations", flush=True)
    t0 = time.perf_counter()
    decisions, conversations = {}, []
    for answer, messages in parallel(decide, batches):
        conversations.append((messages, [d["ip"] for d in answer if d["ban"]]))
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

    def finish(conversation: tuple) -> dict:
        """Prompt 2 in the conversation of one batch: final durations of its banned IPs."""
        messages, ips = conversation
        return durations(messages, {ip: survival[ip] for ip in ips if ip in survival})

    todo = [c for c in conversations if any(ip in survival for ip in c[1])]
    print(f"Durations: {len(banned)} IPs in {len(todo)} conversations", flush=True)
    t0 = time.perf_counter()
    for result in parallel(finish, todo):
        for ip, (hours, reason, reviewed) in result.items():
            d = decisions[ip]
            d.update(recommended_ban_hours=survival[ip]["evidence"]["recommended_ban_hours"],
                     ban_hours=hours, reviewed=reviewed, duration_reason=reason)
            log(t0, f"{label[ip]:>7} survival {d['recommended_ban_hours']} h -> ban {hours} h"
                    f"{'' if reviewed else ' (no valid answer: survival kept)'}")
    return list(decisions.values())
