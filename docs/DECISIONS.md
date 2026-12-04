# DECISIONS.md

HH:MM — who — what — why

10:45 — A — Role 3 citizen reports done — ported normaliser from preliminary notebook
11:42 — A — PLAN.md aligned to model_combination_recommendation.md — DS fusion replaces weighted sum; Role 3 kept as built (social weight 0.5)
11:58 — A — T1 ingest (schema-driven validator, scenario C overlay, partial mode for holdout) — one validator for all schemas; partial=True is a documented extension
11:58 — A — T2 history generator: 28 d/DMA generated=true, plus 60 labelled episodes — baselines need history; episodes only for offline precision/recall
11:58 — A — T3 temporal role (median/MAD baseline, CUSUM, apparent-loss ratio, signature classifier) — ground_truth_tag never read; stale data caps confidence 0.45
11:58 — A — CONTRACT.md: added run_temporal_role and ingest result shapes — additive only, tell B
12:06 — B — compose skeleton + T7 FastAPI on mock + T8 queue/detail UI + T9 cases/audit (R9, R10, R62) — B builds against web/mock.json until A ships intel.rank(state, as_of); API auto-switches when it exists
12:06 — B — API pydantic models live in server/api/models.py, not shared server/models.py — keeps B in its own folder; mirrors CONTRACT.md 1:1
12:06 — B — CONTRACT: added GET /crews — case panel needs crews.csv for the assign dropdown
12:06 — B — audit ts = wall clock (when the human acted); ranking/roles still use the scenario as_of — audit records real human actions, data clock is 2025
12:06 — B — added fastapi, uvicorn, pydantic, httpx to server/requirements.txt — httpx is required by FastAPI's TestClient
12:19 — A — T4 hydraulic role: hybrid score, hand-set weights, feed discount applied to confidence — only 3 pressure events/4 WOs, nothing to learn from
12:19 — A — T5 impact: AHP (CR<0.1) + greedy crew SUGGESTION + fallback ranker — ranking factors explicit; humans assign
12:19 — A — T6 fusion: Dempster-Shafer + rules F1-F9 (F9 = no pressure sensor, conf cap 0.49) — DS gives belief/plausibility/K; F9 follows PDF 'missing data -> low confidence'
12:19 — A — CONTRACT.md: rank/replay API, QueueItem.explanation (additive), pressure_status 'offline' for no-sensor DMAs — keeps B's enum; tell B
12:19 — A — module renamed rank.py -> ranker.py — a submodule named rank shadowed the exported intel.rank function
12:33 — A — validation module is the only reader of ground_truth_tag; writes docs/VALIDATION.md — keeps labels out of ranking, a test enforces it
12:33 — A — CLI `python -m server.ingest.cli ingest|scenario|validate` — PDF section 9 asks for a documented CLI/API/watcher for scenarios
12:33 — A — Scenario D 12-03 (heat tag) judged correct when the surge is named and the earlier leak is still flagged — multi-cause, shown unadjusted as 1 FP in VALIDATION.md
12:33 — A — ARCHITECTURE.md + RESPONSIBLE_DESIGN.md added — deliverables 3 and 6 of section 13
12:38 — B — T10 wired real intel.rank_detail; /queue serves a cached ranking recomputed on replay/ingest/toggle — rank takes ~80 ms, keeps GET /queue fast for the load test
12:38 — B — model down → serve LAST GOOD ranking (all review_required + caveat), mock only if intel cannot load — showing mock data as real after a failure would be misleading
12:38 — B — Scenario E work-order merge closes the DMA's open case as actor system:work_order_update, owner preserved (creates a case owned by the WO owner if none) — §9 "Case closed in audit"
12:38 — B — CONTRACT: added GET /map, POST /scenarios/reset, GET /cases/export.csv, GET /admin/fail, /admin/fail/{role|model|db}?on=, X-Queue-Source header; QueueItem allows A's extra fields — T11/T12 needs, additive only
12:38 — B — T13: api image runs as non-root, chmod a+rX (host dirs are 700); web = vite build + vite preview with /api proxy; Prometheus behind --profile observability — no nginx needed, stays in approved stack
12:38 — B — test_health rewritten: MDP-007 offline only after Scenario C replay (real rank() baseline has it live) — old test assumed mock data
12:44 — A — rehearsed B, C, A, D, E and failure switches through the real API; added test_demo_e2e.py and docs/DEMO.md — the demo is now a regression test with real numbers; docker daemon was down so the clean-machine compose run is still open
13:01 — A — README.md written from commands verified locally (uvicorn path run, compose config validated, docker build not run) — freeze block asks for setup instructions; R59 stays B's to tick
