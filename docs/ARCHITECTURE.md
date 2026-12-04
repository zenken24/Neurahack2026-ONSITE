# ARCHITECTURE.md

Ingest → roles → fusion → app → monitoring. Every box below is a module you can open.

```mermaid
flowchart LR
  subgraph Ingest["Ingest (A) server/ingest"]
    SRC["Data_Pack samples + scenarios<br/>CSV / JSON"] --> VAL["validate.py<br/>schema-driven, reject + log"]
    GEN["history.py<br/>28 d generated=true"] --> VAL
    CLI["cli.py<br/>ingest · scenario · validate"] --> VAL
    VAL --> ST[("State<br/>intel/state.py<br/>tables + feed status + disabled roles")]
    SCN["scenarios.py + state.apply_scenario<br/>C feed overlay · E work-order merge"] --> ST
  end
  subgraph Roles["Roles (A) server/intel — all take as_of"]
    ST --> R1["1 Temporal / NRW<br/>median-MAD, CUSUM, apparent loss,<br/>billing vs surge vs loss"]
    ST --> R2["2 Hydraulic / stress<br/>pressure events, WO age vs SLA,<br/>feed reliability"]
    ST --> R3["3 Citizen reports<br/>BN/EN/Banglish, landmark→DMA, dedup"]
  end
  R1 --> F
  R2 --> F
  R3 --> F
  F["Fusion — Dempster–Shafer + policy F1–F9<br/>belief · plausibility · conflict K<br/>confidence · review_required · next step"]
  F --> R4["4 Impact ranker<br/>AHP · critical sites · SLA · crews (suggest only)<br/>fallback ranker"]
  R4 --> Q["rank(state, as_of) → QueueItem[]<br/>+ English card + Bangla alert"]
  subgraph App["Platform (B) server/api · web/"]
    Q --> API["FastAPI<br/>/queue /dma /cases /ingest /scenarios"]
    API --> UI["React operator UI<br/>queue · map · case + audit"]
    API --> CASE[("cases + audit")]
  end
  subgraph Mon["Monitoring (B)"]
    API --> OBS["/health · /metrics · JSON logs<br/>fusion + case events"]
    OBS --> LT["locust load test"]
  end
  VAL -. "ground_truth_tag split off" .-> OFF["intel/validation.py<br/>OFFLINE only → docs/VALIDATION.md"]
```

## Where the safety rules live
| Rule | Where |
|---|---|
| No high confidence on stale/missing data | temporal (stale flags cap 0.45), hydraulic (feed reliability), fusion F2 / F9 |
| Low confidence → human review, never auto-dispatch | fusion F7; `impact.assign_crews` only *suggests* and skips review-required items |
| One role down → fuse the rest, show the gap | `ranker.run_roles` + fusion F6 + `roles_missing` |
| Model/impact unavailable → fallback ranker | `impact.fallback_priority`, every item flagged for manual review |
| Invalid ingest → reject + log | `validate.ingest_source`, `cli ingest` |
| Scenario clock, never wall clock | `as_of` argument everywhere (test scans for `now()`) |
| `ground_truth_tag` never ranks | split at ingest; only `validation.py` reads it (test) |

Roles are separable: each returns the same `RoleOutput` shape (`docs/CONTRACT.md`), and fusion treats a `down` role as a gap, not as "no evidence".
