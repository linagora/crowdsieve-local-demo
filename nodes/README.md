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

| Folder | Role |
|---|---|
| [`MLmodels/`](MLmodels/) | Models that look at each alert from one angle and output a JSON opinion | 
| `DecisionAgent/` | LLM agent (Qwen) that decides whether to ban, from the aggregated opinions | 
| `ReviewAgent/` | Agent that reviews the ban and its duration | 
