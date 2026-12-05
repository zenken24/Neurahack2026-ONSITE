# Water Loss & Leak Prioritization Command Platform

NeuraHack 2026 Final. A command platform that ranks **suspected water loss** across DMAs (district metered areas) for **human verification**. It fuses four roles (temporal/NRW anomaly, hydraulic stress, citizen reports in Bangla/English/Banglish, impact) with Dempster–Shafer fusion and a policy layer. It never dispatches, changes billing or controls valves. All data is synthetic; CPU only.

**Live demo:** https://nrw-command-three.vercel.app (UI on Vercel, API on Render's free tier). The first load can take 30–60 s while the API wakes up. Start from **Reset** in the demo panel. Cases are not kept across API restarts; for the judged demo, run the Docker stack below.

## Run it (one command)
Prerequisites: Docker 24+ with compose v2. No GPU, no secrets.
```bash
docker compose -f deploy/docker-compose.yml up --build -d
# optional Prometheus on :9090
docker compose -f deploy/docker-compose.yml --profile observability up --build -d
```
Confirm health:
```bash
curl -s localhost:8000/health     # "status": "ok", "queue_source": "intel", all four roles "ok"
curl -s localhost:8000/queue | head -c 300
```
Operator UI http://localhost:5173 · API docs http://localhost:8000/docs · metrics `localhost:8000/metrics`.

`Data_Pack/` and the generated history `data/` are baked into the API image and loaded at start-up (validated; bad rows are rejected and logged). Optional `ADMIN_TOKEN` guards `/admin/*`; set it in your shell, never in the repo.

Rebuild after changing code: `docker compose -f deploy/docker-compose.yml down && docker compose -f deploy/docker-compose.yml up -d --build`. Add `-v` to `down` to wipe saved cases before a live demo.

### Hosted demo (Render + Vercel)
The API needs a long-running process (scenario state is in memory, cases in SQLite), so only the UI runs on Vercel.
```bash
# API: Render -> New -> Blueprint -> this repo (reads render.yaml). Check <api-url>/health.
cd web && sed 's#__API_URL__#https://<your-api>.onrender.com#' vercel.json.template > vercel.json && npx vercel --prod --yes
```
`ADMIN_TOKEN` is unset there (the demo panel sends no token), so anyone with the URL can replay scenarios or switch parts off: demo use only.

### Without Docker
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r server/requirements.txt
uvicorn server.api.main:app --port 8000            # API
cd web && npm install && npm run dev               # UI on :5173, proxies /api -> :8000
```

## Using the operator UI
Open the UI and use the **Demo & simulation panel** at the top (open by default):
1. **Reset** to the starting state.
2. **Replay a story** (A billing spike, B report flood, C stale pressure, D heat + leak, E repair closed). Each button says what you should see.
3. Click a card in **What to check first** (#1 = most urgent). Each card shows a one-line verdict, confidence, and whether a person must verify. The detail page opens with a summary and the suggested next step; the raw numbers are folded underneath.
4. Open a case, assign a crew (a person chooses; nothing is dispatched), acknowledge, resolve (or **Resolve: false positive**), close. Every step is in the audit trail.
5. **Break a part on purpose** (a role, the whole ranking engine, or the case database) to show the platform keeps working. Click again to recover.

## Load the Data_Pack and replay scenarios
The scenario clock is fixed in 2025 (never the wall clock). Start every demo from a reset: replays accumulate.
```bash
curl -XPOST localhost:8000/scenarios/reset
curl -XPOST localhost:8000/scenarios/b/replay      # report flood      (a..e: billing, flood, stale pressure, heat+leak, closure)
curl -XPOST localhost:8000/scenarios/c/replay      # stale / offline pressure
curl -XPOST 'localhost:8000/admin/fail/temporal'   # resilience: a role down; add ?on=false to recover
```
Command line (no server needed):
```bash
python3 -m server.ingest.cli ingest dma_metrics Data_Pack/samples/invalid_ingest.csv   # 6 rejects with reasons, exit 2
python3 -m server.ingest.cli scenario c                                                # apply a scenario, print the ranked queue
python3 -m server.ingest.history                                                       # regenerate data/ (seeded, generated=true)
python3 -m server.intel.validation                                                     # offline validation -> docs/VALIDATION.md
```

## Tests
```bash
python3 -m pytest server/tests -q      # 68 tests: ingest, roles, fusion, API, and the B/C demo end to end
python3 deploy/rehearse.py http://localhost:5173 2     # replays Scenarios B and C through the UI path and checks every number DEMO.md promises
python3 -m server.intel.robustness     # offline: harder episodes, detection curve, sensitivity sweeps (also in docs/VALIDATION.md)
python3 deploy/resilience_demo.py http://localhost:8000              # role/model/db failure evidence (docs/RESILIENCE.md)
pip install -r deploy/requirements-loadtest.txt && bash deploy/loadtest.sh http://localhost:8000 60s   # load test, see docs/LOADTEST.md
```

## How it works
Ingest → four roles → fusion → ranked queue → app → monitoring. See `docs/ARCHITECTURE.md` (diagram).

| Role | What it does |
|---|---|
| Temporal / NRW | Per-DMA 28-day median/MAD baseline, CUSUM, apparent-loss ratio; separates billing artefact, demand surge and suspected physical loss |
| Hydraulic / stress | Pressure events, work-order age vs SLA, discounted by feed health (live / stale / offline) |
| Citizen reports | Normalise Bangla/Banglish, landmark → DMA, dedup, intent; a flood of reposts lowers confidence |
| Fusion | Dempster–Shafer belief / plausibility / conflict, then rules F1–F9 → confidence, `review_required`, next safe step |
| Impact | AHP over belief, excess loss, critical sites within 400 m, SLA, population; crews are *suggested* only |

Every queue item shows its factors, evidence (with timestamps), caveats, confidence, and an English card plus a Bangla alert built only from stored evidence. No LLM is used.

## What the evidence says (and its limits)
All numbers are in `docs/VALIDATION.md`; they come from synthetic history, so they are a regression guard and not field accuracy.
- 22/22 labelled rows correct; 5/5 duplicate reports linked; 11/12 reports mapped to the right DMA without hints (1 sent to review).
- Harder synthetic episodes (more noise, missing days, drift, small leaks, a leak under a billing batch): precision 1.0 at every level; recall 1.0 easy and medium, 0.8 hard.
- Detection limit: leaks under about 8% of night flow are not detected; 12% and above always are.
- Robustness: shaking the fusion and AHP numbers by ±20% (60 draws) keeps every scenario conclusion in 59–60 of 60 draws. A wrong anchor day (±10%) can swap the top two (MDP-007 and GUL-014) and flip Scenario C or E in some draws.
- Four DMAs have no pressure sensor, so their confidence is capped and they are marked for review.

## Safety rules enforced in code
Low confidence, stale/missing data, a missing role or an unavailable model forces `review_required`; stale data never shows high confidence; no automatic dispatch; wording is "suspected loss / needs verification"; report text is redacted in logs; `ground_truth_tag` is never used for ranking (a test enforces it).

## Documents
| File | Contents |
|---|---|
| `docs/SPEC.md` | Numbered requirements quoted from the problem statement, with status |
| `docs/PLAN.md` | Plan, roles, schedule |
| `docs/CONTRACT.md` | Python and HTTP shapes shared by intelligence and platform |
| `docs/ARCHITECTURE.md` | Diagram and where each safety rule lives |
| `docs/DATA_NOTE.md` | How data was generated, assumptions, hand-set parameters, limits |
| `docs/VALIDATION.md` | Evidence and validation approach (regenerated by the validation command) |
| `docs/RESPONSIBLE_DESIGN.md` | Human review boundaries, false positives, limitations |
| `docs/DEMO.md` | Rehearsed demo script with real numbers |
| `docs/DECISIONS.md` | Time-stamped decision log |
| `docs/LOADTEST.md` | Load-test method and results for `GET /queue` (10/25/50 users) |
| `docs/RESILIENCE.md` | Evidence for role, model and database failure handling |
| `deploy/README.md` | Operator runbook: start, clean start, rehearsal, failure switches |
| `render.yaml`, `web/vercel.json.template` | Hosted demo: API on Render, UI on Vercel (`/api` rewritten to the API) |
