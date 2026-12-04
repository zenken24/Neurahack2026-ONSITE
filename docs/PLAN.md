# PLAN.md: Water Loss & Leak Prioritization Command Platform

NeuraHack 2026 Final · 7 hours · 2 people (A = Intelligence, B = Platform) · CPU only

> Source of truth: `NeuraHack_2026___AI_Hackathon_Problem_Statement.pdf` + `Data_Pack/README.md`.
> Requirements are numbered in `docs/SPEC.md`, API shapes are in `docs/CONTRACT.md`, and decisions are logged in `docs/DECISIONS.md`.
> Model choices and their rationale: `docs/model_combination_recommendation.md` (intelligence + fusion = 25/100 points; the other 75 go to app, ingest, resilience, deploy, docs).

---

## 0. Status

| Part | Owner | Status |
|---|---|---|
| Role 3: Citizen reports (`server/intel/reports.py`) | A | **DONE.** 9 tests pass, and Scenario B replays correctly |
| Text normaliser (`server/intel/text_norm.py`, ported from preliminary notebook) | A | **DONE** |
| T1 ingest + validation (`server/ingest/validate.py`, `scenarios.py`) | A | **DONE.** schema-driven, `invalid_ingest.csv` → 6 rejects |
| T2 history generator (`server/ingest/history.py`, `data/`, `docs/DATA_NOTE.md`) | A | **DONE.** 28 d × 8 DMAs, `generated=true`, seeded |
| T3 Role 1 temporal (`server/intel/temporal.py`) | A | **DONE.** 22 tests pass in total |
| Compose skeleton (`deploy/`) | B | **DONE.** superseded by T13 (verified up + healthy) |
| T7 FastAPI on mock data (`server/api`) | B | **DONE.** `/queue`, `/dma/{id}`, `/dma/{id}/reports`, `/crews`, `/health`; now serves real `intel.rank` (T10), mock only if intel cannot load |
| T8 Queue UI + detail page (`web/`) | B | **DONE.** queue, evidence card, signals-disagree box, sparkline, reports table, Bangla alert, ops strip |
| T9 Case model + transitions + audit | B | **DONE.** SQLite, state machine, 409 on illegal transition, audit notes redacted; 6 API tests |
| T4 Role 2 hydraulic (`server/intel/hydraulic.py`) | A | **DONE.** feed discount live 1.0 / stale 0.4 / offline 0.1 |
| T5 Role 4 impact + AHP + crew suggestions (`server/intel/impact.py`) | A | **DONE.** AHP consistency ratio ≈ 0 |
| T6 DS fusion + policy F1–F9, EN/BN templates, `rank()` (`fusion.py`, `explain.py`, `state.py`, `ranker.py`) | A | **DONE.** `server.intel.rank` is live; scenarios A–E replay via `apply_scenario` |
| T14 scenarios A–E, holdout/validation (`server/intel/validation.py`, `docs/VALIDATION.md`), CLI (`server/ingest/cli.py`), `docs/ARCHITECTURE.md`, `docs/RESPONSIBLE_DESIGN.md` | A | **DONE.** 22/22 labelled rows, scenario checklist all green |
| T10 wire real `rank()` | B | **DONE.** `/queue` = `intel.rank_detail` (cached, re-ranked on replay/ingest/toggle); model down → last good snapshot + review; `/ingest/{source}`, `/scenarios/{a..e}/replay`, `/scenarios/reset` |
| T11 map | B | **DONE.** Leaflet: 2 polygons + 8 centroids coloured by rank, dashed = review, critical sites |
| T12 `/metrics` + JSON logs + `/admin/fail` | B | **DONE.** Prometheus metrics, JSON logs for every logger, toggles for roles/model/db, UI demo controls + banners |
| T13 Dockerfiles + compose | B | **DONE.** `docker compose -f deploy/docker-compose.yml up --build -d` verified healthy; Prometheus via `--profile observability` |
| T15 locust + `LOADTEST.md` | B | **DONE.** GET /queue, 10/25/50 users × 60 s on compose: 0 errors, p50 6–8 ms, p95 21–240 ms; raw CSVs in `docs/loadtest/` |
| T16 resilience demo | B | **DONE.** `deploy/resilience_demo.py` → `docs/RESILIENCE.md`: invalid ingest, role down, model down (snapshot), DB down (read-only), Scenario C stale + no auto-dispatch |
| Clean-machine check + rehearsal (B side) | B | **DONE.** fresh clone → no-cache build → healthy in 60 s; `deploy/rehearse.py` B+C ×2 all checks pass; UI screenshots, 0 console errors; fixed: duplicated evidence lines, 6 h window vs table counts, ops strip stale/offline/no-sensor |
| Freeze (B side) | B | **DONE.** `deploy/README.md` runbook; verified README's no-Docker path (rehearse pass) and `--profile observability` (Prometheus up=1); no code changes |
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
| DMA-JTR-002 (Scenario A in the model-recommendation prototype) | consumption +37%, inflow +0.4%, apparent-loss ratio −0.357 | Billing artefact, not loss. **Note:** `Data_Pack/README.md` names DHN-003 on 11-30 for this signature. Confirm which DMA Scenario A uses before writing tests. |
| Prototype fusion on Scenario B | DHN-003: k_eff = 3.5, conflict K = 0.29, belief 0.07 | Confidence low, `review_required`, verification first |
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
| Fusion, AHP, greedy crew assignment | hand-written (numpy) | no new dependency |
| **Optional, need approval** | PuLP/OR-Tools (ILP crews), LightGBM (learned ranker), multilingual MiniLM (cross-script duplicates) | only if time allows; each has a rule-based default |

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
- Also compute the apparent-loss **ratio** `(inflow − metered)/inflow`; the rule-based signature classifier separates billing artefact / demand surge / physical loss.
- Optional second opinion: IsolationForest on `[Δnight-flow, Δapparent-loss ratio, Δinflow, Δconsumption]`.
- The data is daily and has only 1–4 days per DMA, so the 28-day baseline comes from the generated history. Until it exists, the first observed day is a stand-in.
- Patterns emitted: `night_flow_uplift`, `apparent_loss_widening`, `billing_artifact`, `demand_surge`. That covers the "≥2 risk pattern types".
- Validation: `holdout_injection.csv` (BRD-005 leak must score high; UTT-011 must not). Report precision on the generated leak/artifact labels; `ground_truth_tag` is used **only** here.

### Role 2: Hydraulic / stress (`intel/hydraulic.py`, A)
- Inputs: `pressure_events`, `work_orders`, Scenario C `pressure_feed_status`.
- Pressure arrives as **events** (no time series, no pipe topology), so this is a hybrid score, not a hydraulic model: event severity and duration, kPa drop, open suspected-leak work-order age vs SLA (`sla_hours_remaining`), demand-vs-inflow consistency.
- Weights: set by hand, or fitted by logistic regression on the generated episodes.
- **Feed reliability discount** applied to the role's output: `live` 1.0, `stale` 0.4, `offline` 0.1 (status `degraded`). Keep the last known reading **with its original timestamp**.
- **No pressure event is not evidence of no leak.** Treating it as evidence caused false conflict in Scenario D (K = 0.26) in the prototype.

### Role 3: Citizen reports ✅ (`intel/reports.py`, done)
- validate → normalise (BN/EN/Banglish, transliteration) → own language detection (label not trusted) → DMA by **hint > gazetteer alias > lat/lon polygon > nearest centroid**, ambiguous ("Mirpur" alone) → review → issue type (lexicon + TF-IDF prototype fallback) → **dedup** (`duplicate_of` + char n-gram TF-IDF cosine ≥ 0.75, same DMA, ≤ 120 min) → score per DMA.
- As built: scoring window 6 h; channel weights call_center 1.0, ward_booth 1.0, app 0.9, social **0.5**; unique reports (after dedup) count once each.
- The recommendation describes an **effective independent count k_eff** (one vote per duplicate cluster; social 0.4) and intent clusters on (DMA, intent, 6 h). The shipped code uses social 0.5 and has no separate `k_eff` field. We keep the code (Role 3 is DONE, do not rewrite); log it in DECISIONS.md if the numbers should be aligned later. A multilingual MiniLM for cross-script duplicates is optional.
- Social-heavy amplified floods raise the score but **lower confidence** (`viral_suspect`); report confidence is capped at 0.80; always `verification_first`.
- Also returns `annotated` rows (for the UI table), `review` (unmapped/conflicting reports), `rejected`, and a **Bangla alert sentence** that cites only computed fields.
- Run it: `python -m server.intel.reports Data_Pack/scenarios/scenario_b_report_flood/citizen_reports_burst.csv`

### Role 4: Impact ranker (`intel/impact.py`, A)
- **AHP-weighted multi-criteria score**: fused leak belief, estimated excess loss (kL/day), critical-site weight (clinic/hospital > school, within 400 m of the DMA centroid or polygon), SLA urgency, `population_est`. Multiply by a confidence factor. Weights and factors are explicit and visible in the UI.
- Then **greedy crew assignment** by crew type, shift and `max_jobs_per_shift` (`crews.csv`). Optional: ILP (PuLP/OR-Tools).
- Optional learned ranker (LightGBM on generated episodes), with the AHP score kept as the **fallback ranker** when the model is down (PDF §10).
- Output: `impact` score + `nrw_band_kl_day` + `critical_sites_400m` + assignment. A DMA that does not get a slot because crews are full shows **"queued — capacity"**, not "no crew of this type".

### Fusion (`intel/fusion.py`, A): Dempster–Shafer + policy layer, explicit, logged, versioned
- **Dempster–Shafer** over {physical loss, no physical loss} with an explicit **ignorance mass**. Roles 1–3 each give a mass function; each is **reliability-discounted** first (stale/estimated data, feed status). Role 4 ranks after fusion.
- Outputs: **belief**, **plausibility**, **uncertainty** (plausibility − belief), **conflict K**. Put them in `QueueItem.factors{}` (no shape change to CONTRACT.md).
- The **policy layer** (rules F1–F8 below) maps belief/uncertainty/K to `confidence`, `review_required`, degraded mode and `next_step`.
- Lessons from the prototype (build these in):
  1. **"No reports" is not "role down".** A role that ran and found nothing returns a vacuous mass {Θ: 1}. Only a real failure counts as a gap ("fuse remaining roles + surface gap").
  2. **No pressure event is not evidence of no leak** (it caused false conflict K = 0.26 in Scenario D).
  3. **Degraded mode is a rule**: any stale or offline input forces confidence "low", `review_required`, no auto-dispatch, even if belief > 0.5.
  4. **A confirmed repair is evidence.** Merge work-order updates before fusion and resolve pressure events that began before `closed_at`; otherwise Scenario E stays flagged.
  5. **TODO:** MDP-007 offline (belief 0.42, plausibility 1.00) currently says "monitor". Better rule: plausibility > 0.8 with degraded data → "verify when feed recovers / manual check".
- Fallback if DS is late: weighted sum `0.35·temporal + 0.20·hydraulic + 0.20·reports + 0.25·impact` (renormalised over roles that are up) plus F2/F7.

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

### 4b. Acceptance targets (prototype check on the real Data_Pack; assert in tests/replay)
**Status:** built. `server/tests/test_fusion_rank.py` asserts the *relationships* below (order, review flags, rules fired, confidence caps), not the decimals; our DS mappings differ slightly from the prototype (e.g. B: belief 0.13, K 0.19, confidence 0.45; C: GUL-014 0.58, MDP-007 0.45; base queue MDP-007 0.765 > GUL-014 0.711).
The baseline in the prototype is the first observed day per DMA; values for JTR-002 and E depend on the generated history and may shift.

| Case | Belief | Plausibility | K | Confidence | Review | Next step |
|---|---|---|---|---|---|---|
| Baseline GUL-014 | 0.94 | 1.0 | 0.0 | high | False | acoustic survey to verify before excavation |
| A: JTR-002 billing batch | 0.0 | 0.2 | 0.0 | high | False | meter/billing data review (suspected data artifact, not loss) |
| B: DHN-003 report flood | 0.07 | 0.21 | 0.29 | low | True | verification first (reports vs flat DMA metrics) |
| C: GUL-014 stale+estimated | 0.55 | 1.0 | 0.0 | low | True | acoustic survey to verify (human approval; no auto-dispatch) |
| C: MDP-007 offline | 0.42 | 1.0 | 0.0 | low | True | monitor (see lesson 5) |
| D: MDP-007 heat + leak | 0.85 | 1.0 | 0.0 | high | False | acoustic survey to verify |
| E: GUL-014 after closure | 0.16 | 0.28 | 0.07 | high | False | monitor |
| Resilience: B, citizen role down | 0.0 | 0.15 | 0.0 | high | True | monitor |

Ranked queue at 2025-12-01 18:00Z with CREW-N1 only (2 jobs): 1 MDP-007 (0.785, CREW-N1) · 2 GUL-014 (0.784, CREW-N1) · 3 JTR-002 (0.254) · 4 DHN-003 (0.130, **queued — capacity**) · 5 MDP-019 · 6 UTT-011 · 7 BRD-005 · 8 MOT-012.

### 4c. Not used (and why)
- GNN / physics-informed models: no network topology or nodal pressure.
- LSTM / Transformer / TimesNet: daily data, and the history is generated, so they would learn our own generator.
- Fine-tuned BERT: no labelled reports. Lexicon + TF-IDF instead.
- Calibrated hydraulic models / BattLeDIM methods: the spec says to spend time on the platform, not hydraulics.

### Explanation (`intel/explain.py`, A)
Templates in English and Bangla build the priority card (Pattern / Evidence / Impact / Next step / Caveat / Alternatives considered / Human must decide). Bangla alert = reports sentence + metric sentence + confidence sentence. **No LLM required**, and nothing is invented: only evidence fields are used.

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
| **2:30–4:30** | **T4** Role 2 hydraulic + feed discount (0.5 h) · **T5** Role 4 AHP + crew assignment + fallback ranker (0.75 h) · **T6** DS fusion + policy F1–F8 (1 h) + EN/BN templates (0.5 h) · scenario replay B & C | **T10** wire real `rank()` · **T11** map · **T12** `/metrics` + JSON logs + `/admin/fail` toggles · **T13** Dockerfiles + compose | 4:30: B and C replay end-to-end in UI |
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

**Full rehearsed script with real numbers: `docs/DEMO.md`** (reset first; replays accumulate).

**Scenario B (report flood):** baseline queue → `POST /scenarios/b/replay` → DHN-003 rises to rank 4 with `review_required`, next step "verify", confidence 0.45 → open detail: 10 messages → 6 unique, 80% social, metrics flat (F1 fired), Bangla alert → assign to CREW-N1 → ack → audit shows owner and status.

**Scenario C (stale pressure):** replay C → ops strip shows GUL-014 stale (last_live 14:32), MDP-007 offline → their confidence drops below 0.5, rank frozen at 14:32, caveat shown, last readings keep their original timestamps → DHN-003 (live) is unchanged → no auto-dispatch.

## 9. Risks and fallbacks
| Risk | Fallback |
|---|---|
| fusion late | ship weighted sum + F2/F7 first; add DS and rules one at a time |
| optional extras (MiniLM, LightGBM, ILP, IsolationForest) | only if time allows; rule-based defaults already cover the requirement |
| map eats time | drop to a table with ward names (map is "recommended" only) |
| Docker problems on demo laptop | `make run` (uvicorn + vite) documented as plan B |
| merge conflicts | own folders only; `git pull --rebase` before push |

## 10. Housekeeping
- Add `Neurahack2026-main/` (preliminary repo, 67 MB `test.csv`) to `.gitignore`: **do not commit it**.
- `server/requirements.txt` already lists pandas, numpy, scikit-learn, pytest.
