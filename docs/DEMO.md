# DEMO.md: rehearsed demo script (judge picks B or C)

Numbers below come from a real run and are guarded by `server/tests/test_demo_e2e.py`. UI at http://localhost:5173, API at http://localhost:8000 (`/docs` for Swagger), Prometheus at :9090. Setup: see README / `deploy/docker-compose.yml`.
**Always start with `POST /scenarios/reset`** (replays accumulate: B then C shows both).

## 0. 30-second pitch (intelligence)
"Four roles feed one fusion layer. **Temporal** compares each DMA with its own 28-day baseline. **Hydraulic** looks at pressure events and work-order age, discounted by feed health. **Citizen reports** reads Bangla, English and Banglish, maps landmarks to DMAs and collapses duplicates. **Fusion** is Dempster–Shafer: it gives belief, plausibility and conflict, then a policy layer turns that into confidence, review and a next safe step. **Impact** ranks with AHP weights. The system proposes; a person decides. Nothing is dispatched automatically."

## 1. Baseline (before any scenario)
Queue: **1 MDP-007** (0.77, belief 0.89), **2 GUL-014** (0.71, belief 0.88). Both show a suggested crew `CREW-N1` (two slots only). Open GUL-014: night flow 21.5 vs 18.2 baseline, work order WO-8831 open 13.4 days, clinic and school inside, "acoustic survey to verify before excavation (human approval required)".
MDP-007 carries the **multi-cause** caveat (demand surge together with a suspected loss pattern).

## 2. Scenario B: report flood, metrics flat
1. `POST /scenarios/b/replay` (or the UI control). Clock moves to 2025-12-01 17:18Z.
2. **DHN-003 climbs to rank 4** with `review_required`, confidence **0.45** (low), and the next step "Needs verification: call back reporters / site visit before any crew dispatch".
3. Open the detail page: **10 messages, 6 unique**, 80% from social media, DMA metrics flat (night flow 12.4). Rule **F1** fired: reports high while temporal and hydraulic are flat, so hydraulic confidence is halved.
4. Show the Bangla alert (cites only computed numbers) and the reports table (duplicate groups, language label vs detected, review reasons).
5. Say: "No crew is suggested. The first action is a call-back." Create a case, assign (human actor), acknowledge; show the audit trail with owner and status.

## 3. Scenario C: stale / offline pressure
1. Reset, then `POST /scenarios/c/replay`. Clock 2025-12-01 18:00Z.
2. Ops strip: **GUL-014 stale** (last live 14:32Z), **MDP-007 offline** (last live 10:05Z), **DHN-003 live**.
3. GUL-014 and MDP-007 drop to confidence **0.45 (low)**, `review_required`, **rank frozen at their last live time**, no crew suggested. The next step is "Needs verification when the pressure feed recovers (or manual check)", not "monitor", even though belief stays above 0.4.
4. Evidence keeps the **original reading time** (2025-12-01T00:00Z), not the replay time.
5. DHN-003 (live) is unchanged: confidence 0.62, no review.
6. Say: "Belief for GUL-014 fell from 0.88 to 0.58 because the stale feed is discounted, and the policy caps confidence. We never show high confidence on stale data."

## 4. If time allows
| Scenario | Show |
|---|---|
| A (billing spike) | JTR-002: metered +37%, inflow flat, apparent loss negative -> `billing_artifact`, belief 0.02, next step "meter / billing data review (suspected data artifact, not physical loss)" |
| D (heat + leak) | MDP-007 names both causes; the leak is still flagged |
| E (case closure) | Create a case on GUL-014 first. Replay E: WO-8831 merged (owner kept, closure time, resolution code, notes in the audit), belief 0.88 -> 0.00, rank 2 -> 3 |
| Resilience | `POST /admin/fail/temporal` -> queue fuses the rest, `roles_missing`, F6, review. `?on=false` recovers. `/admin/fail/impact` -> fallback ranker. `/admin/fail/model` -> last good snapshot, health `degraded`. Invalid ingest -> 6 rejects with reasons |

## 5. Likely questions
| Question | Answer |
|---|---|
| Why Dempster–Shafer? | It separates "no evidence" (ignorance) from "evidence against", and measures conflict between roles. That is exactly the reports-vs-flat-SCADA case. |
| Why not a neural net? | Daily data, 1-4 real days per DMA, no labels, no topology. A model would learn our own generator. See `docs/model_combination_recommendation.md`. |
| Is the history real? | 28 days per DMA are generated from each DMA's first real day, marked `generated=true`. `docs/DATA_NOTE.md`. |
| Accuracy? | 22/22 labelled rows, 5/5 duplicate links, 11/12 hint-free DMA mappings (1 sent to review). It is a regression guard on small data, not field accuracy. One surge label is missed (MDP-007 11-29). `docs/VALIDATION.md`. |
| False positives? | Billing spikes, demand surges, viral reports, stale data. `docs/RESPONSIBLE_DESIGN.md`. |
| Why do four DMAs show low confidence? | They have no pressure sensor. We cap confidence at 0.49 and ask for review. |
| Does it dispatch? | Never. A crew is only suggested, never for an item that needs review. A person assigns. |
