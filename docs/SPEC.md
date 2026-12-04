# SPEC.md: Numbered requirements

Source: `NeuraHack_2026___AI_Hackathon_Problem_Statement.pdf` (quoted word for word; nothing reworded or added).
Each line: `R<n> (§section): "quote"`, followed by its **rubric dimension (weight, §16)** and **owner** (A = intelligence/ingest, B = platform).

Rubric (§16): Intelligence & fusion **25** · Operator app & case workflow **20** · Data ingest & scenarios **15** ·
Resilience & safe behavior **15** · Deployment, observability & load test **15** · Documentation & problem understanding **10**.

Tick `[x]` only when the requirement is met in code, and point to the file.

---

## Constraints

- **CPU only**: "Compute: CPU only (GPU not required)" (cover).
- **7 hours**: "Final duration: 7 hours" (cover).
- **No PII**: "Out of scope: … real customer PII" (§5); "Use synthetic or anonymized identities only in demos." (§15); "redact PII in logs" (§11).
- **No auto-dispatch**: "Low confidence | Human review; no auto-dispatch" (§10); "No punitive automation." (§15); "Must not: … change billing or service automatically; control physical valves" (§3).
- **Wording**: "Wording: suspected loss, needs verification, unusual pattern." (§15). Never "theft", "illegal" or "proof".

---

## §3 Problem statement: Must-not

- [x] R1 (§3): "Must not: prove illegal use" — Resilience & safe behavior (15) — owner A → server/intel/explain.py, fusion.py (wording tested)
- [x] R2 (§3): "Must not: … change billing or service automatically" — Resilience & safe behavior (15) — owner B → no billing/service endpoints exist; API only reads data and records human case actions
- [x] R3 (§3): "Must not: … control physical valves" — Resilience & safe behavior (15) — owner B → no valve/actuator control anywhere; next_step is advice text for a human
- [x] R4 (§3): "Must not: … show high confidence on stale or missing data." — Resilience & safe behavior (15) — owner A → server/intel/fusion.py (F2, F9; test_fusion_rank.py)

## §6 Functional expectations

- [x] R5 (§6): "Mandatory | Ingest ≥2 source types (e.g. DMA metrics + reports or work orders)" — Data ingest & scenarios (15) — owner A → server/ingest/validate.py, server/ingest/cli.py (metrics, work orders, pressure events, reports)
- [x] R6 (§6): "Mandatory | ≥2 risk pattern types with evidence (not only threshold coloring)" — Intelligence & fusion (25) — owner A → server/intel/temporal.py, hydraulic.py, reports.py
- [x] R7 (§6): "Mandatory | Ranked queue with explicit ranking factors" — Operator app & case workflow (20) — owner A → server/intel/ranker.py (factors, AHP weights)
- [x] R8 (§6): "Mandatory | Lower confidence or safe fallback when data is missing, late, or conflicting" — Resilience & safe behavior (15) — owner A → server/intel/fusion.py
- [x] R9 (§6): "Mandatory | Case workflow: assign → act → resolve/escalate with visible status" — Operator app & case workflow (20) — owner B → server/api/cases.py, web/src/CasePanel.jsx
- [x] R10 (§6): "Mandatory | Operator-facing application (working UI; not submission by notebook alone)" — Operator app & case workflow (20) — owner B → web/src (React UI; queue is mock until intel.rank ships)
- [x] R11 (§6): "Mandatory | Meaningful AI / ML / NLP / statistics / optimization (not decorative)" — Intelligence & fusion (25) — owner A → server/intel/fusion.py, temporal.py, reports.py
- [x] R12 (§6): "Mandatory | Reproducible deploy, observability, resilience demo, load-test evidence" — Deployment, observability & load test (15) — owner B → deploy/docker-compose.yml, /health + /metrics, docs/RESILIENCE.md, docs/LOADTEST.md
- [x] R13 (§6): "Recommended | Map or ward context" — Operator app & case workflow (20) — owner B → web/src/MapView.jsx, GET /map
- [x] R14 (§6): "Recommended | … citizen report NLP (BN/EN)" — Intelligence & fusion (25) — owner A → server/intel/reports.py
- [x] R15 (§6): "Recommended | … Bengali/Banglish alert sample" — Operator app & case workflow (20) — owner A → server/intel/explain.py, reports.py
- [x] R16 (§6): "Optional | Rainfall context, crew scheduling sketch, asset graph" — Intelligence & fusion (25) — owner A → server/intel/impact.py (crew scheduling sketch only: no rainfall context, no asset graph)

## §7 Intelligence: at least three roles + fusion

- [x] R17 (§7): "Each role must be easy to identify in your architecture and in your demo, whether it is a module, a service or a pipeline stage. All of them feed a single fusion + ranking outcome." — Intelligence & fusion (25) — owner A → server/intel/ranker.py
- [x] R18 (§7): "Temporal / NRW anomaly | Baseline, CUSUM, STL, isolation forest, night-flow regression" — Intelligence & fusion (25) — owner A → server/intel/temporal.py
- [x] R19 (§7): "Hydraulic / stress | Pressure vs demand; work-order age; hybrid rules + learned weights" — Intelligence & fusion (25) — owner A → server/intel/hydraulic.py
- [x] R20 (§7): "Citizen reports | Dedup, cluster, landmark→DMA; TF-IDF / small text models" — Intelligence & fusion (25) — owner A → server/intel/reports.py
- [x] R21 (§7): "Impact ranker | LightGBM/sklearn; multi-criteria score with constraints" — Intelligence & fusion (25) — owner A → server/intel/impact.py
- [x] R22 (§7): "Explanation (optional) | Template or RAG/LLM bound to stored metrics (do not invent readings)" — Intelligence & fusion (25) — owner A → server/intel/explain.py
- [x] R23 (§7): "Fusion (mandatory): a dedicated policy layer combines the outputs of the roles and deals with conflict. For example, if reports spike while SCADA stays flat, it should go verification-first and lower its hydraulic confidence. It then emits a confidence value or review_required." — Intelligence & fusion (25) — owner A → server/intel/fusion.py
- [x] R24 (§7): "Not sufficient: a single global anomaly score; static dashboard colors that do not reflect real signals; a chatbot that has nothing to do with the queue." — Intelligence & fusion (25) — owner A → server/intel/fusion.py (four fused roles; queue colours and order come from fused belief; no chatbot)

## §9 Scenarios

- [x] R25 (§9): "Make sure you can import or ingest the files under Data_Pack/scenarios/, using a CLI, an API, or a file watcher that you document. Prepare both B and C." — Data ingest & scenarios (15) — owner A → server/ingest/cli.py (`scenario a..e`, `ingest`); also POST /scenarios/{a..e}/replay (server/api) over intel.apply_scenario
- [x] R26 (§9): "A | Billing-cycle consumption spike | Distinguish artifact vs physical loss; adjust confidence" — Data ingest & scenarios (15) — owner A → server/tests/test_fusion_rank.py
- [x] R27 (§9): "B | Many duplicate reports, stable DMA metrics | Report-driven suspicion; verification-first; dedup" — Data ingest & scenarios (15) — owner A → server/tests/test_fusion_rank.py
- [x] R28 (§9): "C | Stale / delayed pressure ingest | Degraded mode; timestamps; no false high certainty" — Data ingest & scenarios (15) — owner A → server/tests/test_fusion_rank.py
- [x] R29 (§9): "D | Heat demand + real leak in one DMA | Multi-cause narrative" — Data ingest & scenarios (15) — owner A → server/tests/test_fusion_rank.py
- [x] R30 (§9): "E | Work order closed; metrics normalize | Case closed in audit; rank refresh" — Data ingest & scenarios (15) — owner B → POST /scenarios/e/replay closes the case in audit, re-ranks (server/api/cases.py)
- [x] R31 (§9): "Scenario C (JSON): apply each sensor's supplied status and last_live_at per DMA. DMA-GUL-014 is stale, DMA-MDP-007 is offline, and DMA-DHN-003 is live. Apply the dma_metric_overlay flags while retaining the last known readings and their original observation timestamps. The overlay timestamp records when the flags apply. Lower confidence for the affected DMAs." — Data ingest & scenarios (15) — owner A → server/ingest/scenarios.py, server/intel/state.py
- [x] R32 (§9): "Scenario E: merge work_order_update.json into the existing work order by wo_id. Preserve its owner and record the status change, closure time, resolution code, and notes in the audit history. Ingest dma_metrics_normalize.csv as a new observation and refresh the ranking." — Data ingest & scenarios (15) — owner B → cases.apply_work_order_merge: owner preserved; status, closed_at, resolution, notes in audit
- [x] R33 (§9): "Where you can, show ≥2 end-to-end flows: detect → explain → prioritize → assign → monitor → recover." — Operator app & case workflow (20) — owner B → B and C rehearsed twice through the UI proxy (deploy/rehearse.py): detect → explain → prioritize → assign → acknowledge; E adds recover

## §10 Application resilience

- [x] R34 (§10): "Decide how your platform behaves when things fail, and demo at least one of these cases" — Resilience & safe behavior (15) — owner B → POST /admin/fail/{role|model|db} + UI demo controls
- [x] R35 (§10): "Model service unavailable | Fallback ranker + manual review flag" — Resilience & safe behavior (15) — owner A → server/intel/ranker.py, impact.py (fallback ranker)
- [x] R36 (§10): "Invalid ingest | Reject + log" — Data ingest & scenarios (15) — owner A → server/ingest/validate.py, cli.py (6 rejects, logged)
- [x] R37 (§10): "Low confidence | Human review; no auto-dispatch" — Resilience & safe behavior (15) — owner A → server/intel/fusion.py, impact.py
- [x] R38 (§10): "DB/cache issue | Retry, cached snapshot, or degraded read-only UI" — Resilience & safe behavior (15) — owner B → DB down: cached read-only cases, writes 503, SQLite retry (server/api/cases.py)
- [x] R39 (§10): "One role down | Fuse remaining roles; surface gap" — Resilience & safe behavior (15) — owner A → server/intel/ranker.py (roles_missing, F6)

## §11 Deployment and testing

- [x] R40 (§11): "Deploy | Reproducible launch with one documented command or short documented sequence: docker compose up, Kubernetes (manifests, Helm chart or Kustomize, e.g. on kind, minikube or k3s), or an equivalent. Document prerequisites, how to load the Data_Pack, and how to confirm health" — Deployment, observability & load test (15) — owner B → deploy/docker-compose.yml (one command, verified up + healthy)
- [x] R41 (§11): "Observe | Health and logs or metrics (API, ingest, intelligence workers); fusion/case events logged" — Deployment, observability & load test (15) — owner B → GET /health, GET /metrics (Prometheus), JSON logs incl. fusion/case events
- [x] R42 (§11): "Load | Test one meaningful path (prioritization API, ingest, or dashboard backend); report latency/errors at modest concurrency" — Deployment, observability & load test (15) — owner B → deploy/locustfile.py + deploy/loadtest.sh; GET /queue at 10/25/50 users, 0 errors (docs/LOADTEST.md)
- [x] R43 (§11): "Hygiene | No hard-coded secrets; validate input; redact PII in logs" — Deployment, observability & load test (15) — owner B → ADMIN_TOKEN from env only; pydantic + size limits on input; text_norm.redact on audit notes

## §12 Data pack: known data quirks (one R each)

- [x] R44 (§12): "data_quality_flags is a string in CSV but an array in the schema." — Data ingest & scenarios (15) — owner A → server/ingest/validate.py
- [x] R45 (§12): "duplicate_of is set on only some duplicate reports; the others need text/time similarity." — Data ingest & scenarios (15) — owner A → server/intel/reports.py
- [x] R46 (§12): "Reports mix Bangla, English and Banglish; the language label is not always right (some Banglish text is labelled en); some reports lack lat/lon or are ambiguous." — Data ingest & scenarios (15) — owner A → server/intel/reports.py
- [x] R47 (§12): "Some scenario overlays carry flags but no metric values (scenario C)." — Data ingest & scenarios (15) — owner A → server/ingest/scenarios.py
- [x] R48 (§12): "work_orders.csv writes a missing assignee_role as the literal string null." — Data ingest & scenarios (15) — owner A → server/ingest/validate.py
- [x] R49 (§12): "Some reports have no dma_id_hint; map the landmark or text to a DMA (landmark_gazetteer.csv is a starting point; it is not complete)." — Data ingest & scenarios (15) — owner A → server/intel/reports.py
- [x] R50 (§12): "A billing_batch row raises metered_consumption_kl but not inflow_kl, so apparent loss goes negative. This is the artifact signature, not a leak." — Data ingest & scenarios (15) — owner A → server/intel/temporal.py
- [x] R51 (§12): "samples/invalid_ingest.csv contains rows that must be rejected and logged." — Data ingest & scenarios (15) — owner A → server/ingest/validate.py

### §12 Data pack: other required items

- [x] R52 (§12): "ground_truth_tag, when present, is for your offline validation only – do not feed it into production ranking logic." — Intelligence & fusion (25) — owner A → server/tests/test_fusion_rank.py
- [x] R53 (§12): "You are required to extend the history (generated or public data, clearly labelled) so your temporal baselines cover a meaningful window, and to document that in your data note." — Data ingest & scenarios (15) — owner A → server/ingest/history.py, docs/DATA_NOTE.md
- [x] R54 (§12): "Run invalid_ingest.csv separately to test rejection and logging, including invalid timestamps and DMA IDs absent from the master list." — Data ingest & scenarios (15) — owner A → server/tests/test_ingest.py
- [x] R55 (§12): "Implement ingest that matches the schemas; document any extensions." — Data ingest & scenarios (15) — owner A → server/ingest/validate.py
- [x] R56 (§12): "Extend the metrics history beyond the starter rows (e.g. a multi-week baseline per DMA). Keep original rows unchanged; mark generated rows as such." — Data ingest & scenarios (15) — owner A → server/ingest/history.py
- [x] R57 (§12): "Write a data note (required): how you augmented or generated data, your assumptions, and the limitations." — Documentation & problem understanding (10) — owner A → docs/DATA_NOTE.md

## §13 Required deliverables

- [x] R58 (§13): "1. Working end-to-end application" — Operator app & case workflow (20) — owner B → fresh GitHub clone, `docker compose up --build` (no cache) healthy in 60 s; UI checked in headless Chromium, 0 console errors
- [x] R59 (§13): "2. Setup and deployment instructions (dependencies, how to run)" — Documentation & problem understanding (10) — owner B → README.md (A); commands verified by B from a fresh clone
- [x] R60 (§13): "3. Architecture diagram: ingest → roles → fusion → app → monitoring" — Documentation & problem understanding (10) — owner A → docs/ARCHITECTURE.md
- [x] R61 (§13): "4. Evidence for ≥3 intelligence roles and validation approach" — Intelligence & fusion (25) — owner A → docs/VALIDATION.md
- [x] R62 (§13): "5. Operator UI: queue and/or map, cases, explanations" — Operator app & case workflow (20) — owner B → web/src/Queue.jsx, Detail.jsx, CasePanel.jsx (map is T11)
- [x] R63 (§13): "6. Data note and responsible-design note (human review boundaries)" — Documentation & problem understanding (10) — owner A → docs/DATA_NOTE.md, docs/RESPONSIBLE_DESIGN.md
- [x] R64 (§13): "7. Observability evidence (metrics/logs/dashboards)" — Deployment, observability & load test (15) — owner B → docs/RESILIENCE.md (metrics excerpt), /metrics, JSON logs; docs/loadtest/server_metrics_after.txt
- [x] R65 (§13): "8. Resilience demonstration" — Resilience & safe behavior (15) — owner B → docs/RESILIENCE.md (generated by deploy/resilience_demo.py) + UI demo controls
- [x] R66 (§13): "9. Load-test method and results" — Deployment, observability & load test (15) — owner B → docs/LOADTEST.md + raw CSVs in docs/loadtest/
- [x] R67 (§13): "10. Live demonstration ready" — Operator app & case workflow (20) — owner B → deploy/rehearse.py: 2 rounds × (baseline, B, C), all DEMO.md numbers checked
- [x] R68 (§13): "Recommended: automated ingest tests; model/policy version in API; case audit export." — Deployment, observability & load test (15) — owner B → ingest tests, X-Model-Version/X-Policy-Version headers, GET /cases/export.csv

## §15 Guardrails

- [x] R69 (§15): "Use synthetic or anonymized identities only in demos." — Resilience & safe behavior (15) — owner B → only synthetic Data_Pack IDs; case actors are free-text role names (no PII), notes redacted
- [x] R70 (§15): "Wording: suspected loss, needs verification, unusual pattern." — Resilience & safe behavior (15) — owner A → server/intel/explain.py (tested)
- [x] R71 (§15): "No punitive automation. LLM text must cite evidence fields or be labeled generic guidance." — Resilience & safe behavior (15) — owner A → docs/RESPONSIBLE_DESIGN.md (no LLM; templates cite evidence fields)
- [x] R72 (§15): "Document false positives (e.g. billing spike, demand surge) and limitations honestly." — Documentation & problem understanding (10) — owner A → docs/RESPONSIBLE_DESIGN.md
