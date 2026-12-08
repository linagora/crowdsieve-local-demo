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
                      DecisionAgent/                       LLM (Qwen): ban this IP or not?
                             │
                   ┌─────────┴─────────┐
                  yes                  no
                   │                   │
                   ▼                   ▼
         Random Survival Forest      no ban
         → proposed ban duration
                   │
                   ▼
              ReviewAgent/
           reviews the ban and
              its duration
                   │
                   ▼
                Decision
```

| Folder | Role | Status |
|---|---|---|
| [`MLmodels/`](MLmodels/) | Models that look at each IP from one angle and output a JSON opinion | time model 1 ready, others in progress |
| `DecisionAgent/` | LLM agent (Qwen) that decides whether to ban, from the aggregated opinions | placeholder |
| `ReviewAgent/` | Agent that reviews the ban and its duration | placeholder |
