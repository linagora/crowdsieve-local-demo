# nodes

The steps of the decision pipeline that adds a local AI on top of CrowdSieve:

```
                       data/merged.db
                             │
                             ▼
   ┌───────────────────── MLmodels/ ─────────────────────┐
   │  time models  ·  group models  ·  individual models │   each model: one JSON opinion per IP
   └─────────────────────────┬───────────────────────────┘
                             ▼
                        aggregation                        all opinions on one IP, gathered
                             │
                             ▼
                      DecisionAgent/                       LLM (Qwen), prompt 1: ban this IP or not?
                             │
                   ┌─────────┴─────────┐
                  yes                  no
                   │                   │
                   ▼                   ▼
         Random Survival Forest      no ban
         → proposed ban duration
                   │
                   ▼
              DecisionAgent/                               same conversation, prompt 2:
           sets the final duration                         remembers the evidence and its decision
                   │
                   ▼
                Decision
```

| Folder | Role |
|---|---|
| [`MLmodels/`](MLmodels/) | Models that look at each alert from one angle and output a JSON opinion | 
| `DecisionAgent/` | LLM agent (Qwen), one conversation per batch of IPs: prompt 1 decides whether to ban, from the aggregated opinions; prompt 2 sets the ban duration, from the survival model's proposal | 
