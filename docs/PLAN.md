# PLAN.md: Water Loss & Leak Prioritization Command Platform

NeuraHack 2026 Final · 7 hours · 2 people (A = Intelligence, B = Platform) · CPU only

> Source of truth: `NeuraHack_2026___AI_Hackathon_Problem_Statement.pdf` + `Data_Pack/README.md`.
> Requirements are numbered in `docs/SPEC.md`, API shapes are in `docs/CONTRACT.md`, and decisions are logged in `docs/DECISIONS.md`.

---

## 0. Status

| Part | Owner | Status |
|---|---|---|
| Role 3: Citizen reports (`server/intel/reports.py`) | A | **DONE.** 9 tests pass, and Scenario B replays correctly |
| Text normaliser (`server/intel/text_norm.py`, ported from preliminary notebook) | A | **DONE** |
| Everything else | A/B | TODO (see section 6) |

---

## 1. What we are building (one picture)

```mermaid
flowchart LR
  subgraph Ingest
    S[Data_Pack samples + scenarios] --> V[validate vs schemas<br/>reject+log bad rows]
    G[history generator<br/>generated=true rows] --> V
  end
  V --> DB[(SQLite)]
  DB --> R1[Role 1 Temporal / NRW<br/>night-flow + apparent-loss CUSUM]
  DB --> R2[Role 2 Hydraulic / stress<br/>pressure events, WO age, feed freshness]
  DB --> R3[Role 3 Citizen reports<br/>dedup, landmark→DMA, issue NLP]
  DB --> R4[Role 4 Impact<br/>critical sites, population, SLA, crews]
  R1 & R2 & R3 & R4 --> F[Fusion policy<br/>conflict rules → confidence / review_required]
  F --> Q[Ranked queue + explanation + Bangla alert]
  Q --> API[FastAPI] --> WEB[React operator UI<br/>queue · map · case · audit]
  API --> CASES[(cases + audit)]
  API & F & V --> OBS[/health · /metrics · JSON logs/]
```

**Data facts that drive the design** (from `Data_Pack/`):

| DMA | What the data shows | What the platform must say |
|---|---|---|
| DMA-GUL-014 | night flow 18.2 → 21.5 (+18%), inflow up, `physical_leak_onset` on 12-01; WO-8831 open 13 d; clinic + school inside | **Suspected physical loss**, high rank; Scenario C makes its pressure feed stale, so confidence drops and the rank freezes at 14:32 |
| DMA-MDP-007 | heat surge 11-29 (consumption and inflow up together), then leak (night flow 15 → 22.8) | **Multi-cause** (Scenario D): demand surge + suspected leak |
| DMA-DHN-003 | `billing_batch` 11-30: metered 520.8 > inflow 391.5, so apparent loss goes **negative** | **Data artifact, not a leak** (Scenario A pattern) |
| DMA-DHN-003 (Scen. B) | 10 reports → 6 unique, 80% social, metrics flat | **Report-driven suspicion, verification-first**, no over-certainty |
| Crews | only `CREW-N1` (acoustic) available on 12-01 night, max 2 jobs | Queue must respect **2 dispatchable slots** |

---

## 2. Tech stack (pre-approved; anything else needs asking)

| Layer | Choice | Why |
|---|---|---|
| Backend | Python 3.11, FastAPI, pydantic, uvicorn | fast to build; OpenAPI docs come free |
| Data / ML | pandas, numpy, scikit-learn (TF-IDF, IsolationForest, LogisticRegression) | CPU-only, already used in preliminary |
| Store | SQLite (file volume) + in-memory last-good snapshot | zero ops; snapshot = DB-down fallback |
| Frontend | React + Vite + Leaflet (map) | B knows it; Leaflet draws `dma_boundaries.geojson` + centroids |
| Observability | `prometheus-client` `/metrics`, structured JSON logs, `/health` per component | meets section 11; Grafana optional |
| Load test | locust (headless, CSV report) | one command and a report file |
| Deploy | `docker compose up` (api + web [+ prometheus]) | one documented command |
| Tests | pytest (`server/tests`) | definition of done |

---

## 3. Repo layout and ownership

```
server/
  ingest/      A   loaders, schema validation, scenario replay, history generator
  intel/       A   text_norm.py ✅, reports.py ✅, temporal.py, hydraulic.py, impact.py, fusion.py, explain.py
  api/         B   FastAPI app, routes, cases/audit, health, metrics, failure toggles
  models.py    shared (pydantic: RoleOutput, QueueItem, Case); change only via DECISIONS.md
  tests/       A+B
web/           B   React UI (mock.json first, real API later)
deploy/        B   docker-compose.yml, Dockerfiles, locustfile.py, prometheus.yml
data/          A   generated history CSVs (generated=true)
docs/          both
```

**Contract between A and B:** `intel.rank(state, as_of) -> list[QueueItem]` (`as_of` = scenario/replay clock, never wall clock; the data is from 2025). B builds against `web/mock.json` until A ships it.

---

## 4. The intelligence (rubric: 25 pts)

All roles return the same shape:

```python
RoleOutput(role, dma_id, score: 0..1, confidence: 0..1,
           evidence=[{field, value, baseline, source_ts}], status='ok|degraded|down', flags=[], version)
```

### Role 1: Temporal / NRW anomaly (`intel/temporal.py`, A)
- Inputs: `dma_metrics` (original + generated history).
- Signals per DMA, each measured against **its own** 28-day baseline (median + MAD):
  - night-flow uplift % and robust z-score; **CUSUM** on night flow for drift ("rising for a week");
  - apparent loss = `inflow − metered`, with its z-score;
  - artifact check: `billing_batch` flag **or** metered up while inflow flat, giving apparent loss < 0 → `pattern=billing_artifact`, score suppressed;
  - demand-surge check: metered and inflow both up, night flow flat → `pattern=demand_surge`.
- Patterns emitted: `night_flow_uplift`, `apparent_loss_widening`, `billing_artifact`, `demand_surge`. That covers the "≥2 risk pattern types".
- Validation: `holdout_injection.csv` (BRD-005 leak must score high; UTT-011 must not). Report precision on the generated leak/artifact labels; `ground_truth_tag` is used **only** here.

### Role 2: Hydraulic / stress (`intel/hydraulic.py`, A)
- Inputs: `pressure_events`, `work_orders`, Scenario C `pressure_feed_status`.
- Score = open pressure events (severity, kPa below baseline) + work-order age vs SLA (`sla_hours_remaining`).
- **Freshness**: `live` → normal; `stale` → confidence × 0.5; `offline` → status `degraded`, confidence ≤ 0.3. Keep the last known reading **with its original timestamp**.

### Role 3: Citizen reports ✅ (`intel/reports.py`, done)
- validate → normalise (BN/EN/Banglish, transliteration) → own language detection (label not trusted) → DMA by **hint > gazetteer alias > lat/lon polygon > nearest centroid**, ambiguous ("Mirpur" alone) → review → issue type (lexicon + TF-IDF prototype fallback) → **dedup** (`duplicate_of` + char n-gram TF-IDF cosine ≥ 0.75, same DMA, ≤ 120 min) → score per DMA.
- Social-heavy amplified floods raise the score but **lower confidence** (`viral_suspect`); report confidence is capped at 0.80; always `verification_first`.
- Also returns `annotated` rows (for the UI table), `review` (unmapped/conflicting reports), `rejected`, and a **Bangla alert sentence** that cites only computed fields.
- Run it: `python -m server.intel.reports Data_Pack/scenarios/scenario_b_report_flood/citizen_reports_burst.csv`

### Role 4: Impact ranker (`intel/impact.py`, A)
- critical sites within 400 m of the DMA centroid or polygon (clinic/hospital > school), `population_est`, NRW band (kL/day from apparent-loss uplift), SLA hours left.
- Output: `impact` score + `nrw_band_kl_day` + `critical_sites_400m`.

### Fusion policy (`intel/fusion.py`, A): explicit, logged, versioned
```
priority = 0.35·temporal + 0.20·hydraulic + 0.20·reports + 0.25·impact     (renormalised over roles that are up)
confidence = weighted mean of role confidences, then the rules below
```
| # | Condition | Action |
|---|---|---|
| F1 | reports high **and** temporal + hydraulic flat | `next_step=verify (call-back / site visit)`, hydraulic conf × 0.5, `review_required` (**Scenario B**) |
| F2 | any feed stale/offline for the DMA | confidence cap 0.5, `rank_frozen_at=last_live_at`, caveat text (**Scenario C**) |
| F3 | `billing_artifact` pattern | temporal score × 0.2, caveat "metering artifact, not physical loss" (**Scenario A**) |
| F4 | temporal + reports + hydraulic agree | confidence boost (+0.1), next step "acoustic survey" |
| F5 | `demand_surge` + `night_flow_uplift` | multi-cause narrative (**Scenario D**) |
| F6 | a role is `down` | fuse the rest, list it in `roles_missing`, confidence − 0.15 |
| F7 | confidence < 0.5 | `review_required=true`, **never auto-dispatch** |
| F8 | crews: only N available slots | top-N marked `dispatchable`, rest `queued` |

Every fusion decision is logged as an event: `{dma_id, rules_fired, inputs, output, policy_version}`.

### Explanation (`intel/explain.py`, A)
A template builds the priority card (Pattern / Evidence / Impact / Next step / Caveat / Alternatives considered / Human must decide). Bangla alert = reports sentence + metric sentence + confidence sentence. **No LLM required**, and nothing is invented: only evidence fields are used.

---

## 5. Platform (B)

**API** (`server/api`): `GET /queue`, `GET /dma/{id}`, `GET /dma/{id}/reports`, `POST /ingest/{source}`, `POST /scenarios/{a..e}/replay`, `GET/POST /cases`, `POST /cases/{id}/transition`, `GET /cases/{id}/audit`, `GET /cases/export.csv`, `GET /health`, `GET /metrics`, `POST /admin/fail/{role|db}` (resilience demo). Every response carries `model_version`/`policy_version`.

**Case state machine**: `open → assigned → acknowledged → in_progress → resolved → closed`, plus `escalated` from any step. Each transition writes an audit row `{ts, actor, action, from, to, note}`. Scenario E merges `work_order_update.json` by `wo_id`, **keeps the owner**, and logs closure time, resolution code and notes.

**UI screens**
1. **Queue**: rank, DMA, score bar, confidence chip (green/amber/red), factor chips (temporal/hydraulic/reports/impact), `review_required` badge, freshness/caveat icon.
2. **DMA detail**: evidence card (like PDF section 8), night-flow sparkline vs baseline, report list (dedup groups, language, review reasons), Bangla alert, "signals disagree" box.
3. **Map**: Leaflet polygons/centroids coloured by rank, critical sites.
4. **Case panel**: assign (crew dropdown from `crews.csv`), ack, escalate, close; audit timeline.
5. **Ops strip**: ingest status per feed (live/stale/offline + last_live_at), roles up/down.

**Resilience demos**: (1) `POST /admin/fail/temporal` makes the queue fuse 3 roles and shows the gap; (2) invalid ingest returns `{accepted, rejected[]}` and logs it; (3) DB down serves the cached snapshot read-only with a banner.

**Load test**: locust against `GET /queue` at 10/25/50 users for 60 s. Report p50/p95/p99 + error % in `docs/LOADTEST.md`.

---

## 6. Phase-by-phase plan (parallel)

| Time | A: Intelligence | B: Platform | Sync point |
|---|---|---|---|
| **0:00–0:30** | run scaffold prompt (SPEC/CONTRACT/CLAUDE.md); confirm reports role tests pass | read CONTRACT; `web/mock.json`; compose skeleton | CONTRACT frozen |
| **0:30–2:30** | **T1** ingest + validation for all sample files (`invalid_ingest.csv` → 6 rejects with reasons) · **T2** history generator (28 d/DMA, `generated=true`, seeded leaks/billing/heat) · **T3** Role 1 temporal | **T7** FastAPI on mock data (`/queue`, `/dma`, `/health`) · **T8** queue UI + detail page · **T9** case model + transitions + audit | 2:30: A ships `rank()` with roles 1+3 |
| **2:30–4:30** | **T4** Role 2 hydraulic + freshness · **T5** Role 4 impact · **T6** fusion F1–F8 + explain + Bangla alert · scenario replay B & C | **T10** wire real `rank()` · **T11** map · **T12** `/metrics` + JSON logs + `/admin/fail` toggles · **T13** Dockerfiles + compose | 4:30: B and C replay end-to-end in UI |
| **4:30–5:30** | **T14** scenarios A, D, E · holdout validation numbers · `docs/DATA_NOTE.md` | **T15** locust + `LOADTEST.md` · **T16** resilience demo (role down, invalid ingest, DB snapshot) | |
| **5:30–6:15** | **Both:** clean-machine `docker compose up` from fresh clone · rehearse B and C twice · fix only blockers | | |
| **6:15–7:00** | **FREEZE.** `README` setup, architecture diagram, responsible-design note, demo script. No new features. | | |

**Task rule:** one task per agent prompt, e.g. `Do T3 (R12, R13). Run pytest. Then follow CLAUDE.md.`

---

## 7. Definition of done (per task)
- [ ] matching pytest passes (`python -m pytest server/tests -q`)
- [ ] no high confidence on stale/missing data; `ground_truth_tag` never used in ranking
- [ ] wording: "suspected loss", "needs verification", "unusual pattern"; never "theft"/"illegal"
- [ ] logs redact PII (`text_norm.redact`)
- [ ] DECISIONS.md line + SPEC tick + commit `R<n>: …`

## 8. Demo script (judge picks B or C)

**Scenario B (report flood):** baseline queue → `POST /scenarios/b/replay` → DHN-003 rises with `review_required`, next step "verify", confidence ≈ 0.5 → open detail: 10 messages → 6 unique, 80% social, metrics flat (F1 fired), Bangla alert → assign to CREW-N1 → ack → audit shows owner and status.

**Scenario C (stale pressure):** replay C → ops strip shows GUL-014 stale (last_live 14:32), MDP-007 offline → their confidence drops below 0.5, rank frozen at 14:32, caveat shown, last readings keep their original timestamps → DHN-003 (live) is unchanged → no auto-dispatch.

## 9. Risks and fallbacks
| Risk | Fallback |
|---|---|
| fusion late | ship weighted sum + F2/F7 first; add rules one at a time |
| map eats time | drop to a table with ward names (map is "recommended" only) |
| Docker problems on demo laptop | `make run` (uvicorn + vite) documented as plan B |
| merge conflicts | own folders only; `git pull --rebase` before push |

## 10. Housekeeping
- Add `Neurahack2026-main/` (preliminary repo, 67 MB `test.csv`) to `.gitignore`: **do not commit it**.
- `server/requirements.txt` already lists pandas, numpy, scikit-learn, pytest.
