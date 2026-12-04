# DECISIONS.md

HH:MM — who — what — why

10:45 — A — Role 3 citizen reports done — ported normaliser from preliminary notebook
11:42 — A — PLAN.md aligned to model_combination_recommendation.md — DS fusion replaces weighted sum; Role 3 kept as built (social weight 0.5)
11:58 — A — T1 ingest (schema-driven validator, scenario C overlay, partial mode for holdout) — one validator for all schemas; partial=True is a documented extension
11:58 — A — T2 history generator: 28 d/DMA generated=true, plus 60 labelled episodes — baselines need history; episodes only for offline precision/recall
11:58 — A — T3 temporal role (median/MAD baseline, CUSUM, apparent-loss ratio, signature classifier) — ground_truth_tag never read; stale data caps confidence 0.45
11:58 — A — CONTRACT.md: added run_temporal_role and ingest result shapes — additive only, tell B
