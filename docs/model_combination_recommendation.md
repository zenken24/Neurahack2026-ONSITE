# NeuraHack 2026: recommended model combination for the Data_Pack

## What the problem statement and the data allow
- 7-hour build, CPU only. Intelligence and fusion carry 25/100 points; the other 75 go to the app, ingest, resilience, deployment and documentation.
- `dma_metrics` is **daily**: 4 days for 3 DMAs, 1 day for 5. You must generate and label a multi-week history.
- Pressure arrives as **events** (3 rows) with feed status, not a time series. There is **no pipe topology** and no hydraulic model.
- There are 15 citizen reports in Bangla, English and Banglish, with partial `duplicate_of` labels and partial DMA hints. There are no training labels apart from `ground_truth_tag`, which may be used only for offline validation.

So GNNs, transformers, LSTMs, fine-tuned BERT and hydraulic-model localisation (the top of the literature survey) have **no data to learn from here**. The right choice is the CPU-friendly, label-free end of the survey's ranking, with all the depth put into the fusion policy.

## Recommended combination

| Role | Model | Why it fits this data |
|---|---|---|
| 1. Temporal / NRW anomaly | Per-DMA robust baseline (28-day median/MAD) of **night flow** and **apparent-loss ratio** (inflow − metered)/inflow, plus **CUSUM** for week-long drift, plus a **signature classifier** (rules) for billing artefact vs demand surge vs physical loss. Optional: an **Isolation Forest** on the feature vector [Δnight-flow, Δapparent-loss ratio, Δinflow, Δconsumption] as a second opinion. | Daily data with short history; the README defines the three signatures exactly; the problem statement names CUSUM, STL and isolation forest as examples. Gives the 2+ risk pattern types required. |
| 2. Hydraulic / stress | **Hybrid score:** pressure-event severity and duration, kPa drop, open suspected-leak work-order age vs SLA, demand-vs-inflow consistency. Weights set by hand or fitted by logistic regression on the generated episodes. Each output is discounted by **feed reliability** (live 1.0, stale 0.4, offline 0.1). | Only event-level pressure exists. Feed status is what drives Scenario C. |
| 3. Citizen reports | Text normalisation (Unicode NFC, Bangla→ASCII digits) → **gazetteer alias match** to DMA (more than one match = review) → **char 2–4-gram TF-IDF cosine** + `duplicate_of` union-find for near-duplicates → **bn/en/Banglish intent lexicon** (no_water / low_pressure / leak) → **incident clusters** on (DMA, intent, 6 h window) → **effective independent count** k_eff = one vote per duplicate cluster, weighted by channel (social 0.4, app 0.9, call centre 1.0). Optional: multilingual MiniLM sentence embeddings for cross-script duplicates. | No labels for BERT. TF-IDF alone misses cross-lingual duplicates (shown below). The intent lexicon handles them deterministically on CPU. |
| 4. Impact ranker | **AHP-weighted multi-criteria score:** fused belief in leak, estimated excess loss in kL/day, critical-site weight, SLA urgency, population; multiplied by a confidence factor. Then **greedy or ILP crew assignment** (PuLP / OR-Tools) by crew type, shift and `max_jobs_per_shift`. Optional: LightGBM on generated episodes as a learned ranker, with the AHP score kept as the **fallback ranker** when the model service is down. | Ranking factors must be explicit and visible. Crew limits are given in `crews.csv`. Section 10 requires a fallback ranker. |
| 5. Fusion (mandatory) | **Dempster–Shafer** over {physical loss, no physical loss} with an explicit ignorance mass. Each role is reliability-discounted (stale/estimated data, feed status) before combination. Outputs: belief, plausibility, uncertainty (plausibility − belief), conflict K. A **policy layer** maps these to `confidence`, `review_required`, degraded mode and the next safe step. | It emits exactly what section 7 asks for: conflict handling ("reports spike while SCADA stays flat → verification first"), a confidence value and review_required. It also degrades gracefully when one role is down. |
| Explanation (optional) | **Template text** filled only from stored evidence fields, in English and Bangla. | Section 7 says "do not invent readings"; templates guarantee that. |

## Prototype check on the actual Data_Pack
The baseline in this check is the first observed day per DMA, a stand-in until the 28-day generated history exists.

| Case | Belief in leak | Plausibility | Conflict K | Confidence | Review | Next step |
|---|---|---|---|---|---|---|
| Baseline GUL-014 (leak onset) | 0.94 | 1.0 | 0.0 | high | False | acoustic survey to verify before excavation |
| A: JTR-002 billing batch | 0.0 | 0.2 | 0.0 | high | False | meter/billing data review (suspected data artifact, not loss) |
| B: DHN-003 report flood | 0.07 | 0.21 | 0.29 | low | True | verification first: field check / call-back (reports vs flat DMA metrics) |
| C: GUL-014 stale+estimated | 0.55 | 1.0 | 0.0 | low | True | acoustic survey to verify before excavation (human approval required; no auto-dispatch) |
| C: MDP-007 offline | 0.42 | 1.0 | 0.0 | low | True | monitor |
| D: MDP-007 heat + leak | 0.85 | 1.0 | 0.0 | high | False | acoustic survey to verify before excavation |
| E: GUL-014 after closure | 0.16 | 0.28 | 0.07 | high | False | monitor |
| Resilience: B with citizen role down | 0.0 | 0.15 | 0.0 | high | True | monitor |

Supporting evidence:
- **A.** JTR-002 consumption rose about 37%, inflow +0.4%, apparent-loss ratio −0.357, so it is classified as a billing artefact, not a leak.
- **B.** 10 DHN-003 reports become 6 duplicate clusters and **k_eff = 3.5** (8 of 10 from social media). The DMA metrics are flat, so conflict K = 0.29, confidence is low and the next step is verification first.
- **C.** Discounting drops GUL-014 belief from 0.94 to 0.55. Both C cases are flagged degraded with review required.
- **D.** MDP-007 shows `physical_loss_pattern` and `demand_surge_component` together, with excess loss of 157 kL/day. This is the multi-cause narrative.
- **E.** After the WO-8831 closure is merged and the normalised row is ingested, GUL-014 belief drops from 0.94 to 0.16, which refreshes the rank.

Ranked queue at 2025-12-01 18:00Z under crew limits (CREW-N1 only, 2 jobs):

| Rank | DMA | Score | Belief | Excess loss (kL/day) | SLA (h) | Assignment |
|---|---|---|---|---|---|---|
| 1 | DMA-MDP-007 | 0.785 | 0.85 | 150.0 | 72 | CREW-N1 |
| 2 | DMA-GUL-014 | 0.784 | 0.94 | 37.0 | 36 | CREW-N1 |
| 3 | DMA-JTR-002 | 0.254 | 0.0 | 0.0 | 48 | — |
| 4 | DMA-DHN-003 | 0.130 | 0.07 | 0.0 | 120 | queued (no crew of this type on shift) |
| 5 | DMA-MDP-019 | 0.100 | 0.0 | 0.0 |  | — |
| 6 | DMA-UTT-011 | 0.053 | 0.0 | 0.0 |  | — |
| 7 | DMA-BRD-005 | 0.035 | 0.0 | 0.0 |  | — |
| 8 | DMA-MOT-012 | 0.000 | 0.0 | 0.0 |  | — |

DHN-003 is queued because CREW-N1's two slots are already used, not because no crew of the right type exists. The prototype's message says the latter and should be fixed. The real policy should show "queued — capacity", and the coordinator decides.

## Fusion-policy lessons from the prototype (build these in)
1. **"No reports" is not "role down".** A role that ran and found nothing returns a vacuous mass {Θ: 1}. Only a real failure counts as a gap, triggering "fuse remaining roles + surface gap".
2. **Absence of a pressure event is not evidence of no leak.** Treating it as evidence created false conflict in Scenario D (K = 0.26 before the fix).
3. **Degraded mode is a rule, not just a smaller number.** Any stale or offline input forces confidence "low", review_required, and no auto-dispatch, even if fused belief is still above 0.5.
4. **A confirmed repair is evidence.** Merge work-order updates before fusion, and resolve pressure events that started before `closed_at`. Otherwise Scenario E stays flagged.
5. Still to tune: MDP-007 offline (belief 0.42, plausibility 1.00) currently says "monitor". A better rule is: plausibility > 0.8 with degraded data → "verify when feed recovers / manual check".

## What not to use (and why)
- GNN or physics-informed models: there is no network topology or nodal pressure.
- LSTM, Transformer or TimesNet: daily data, and the history is generated, so they would learn your own generator.
- Fine-tuned BERT: there are no labelled reports. Use a lexicon + TF-IDF, and a multilingual embedding only if time allows.
- Calibrated hydraulic model or BattLeDIM methods: section 12 tells you to spend time on the platform, not hydraulics.

## Suggested 7-hour split for the intelligence track
1. Data generator and labelled 28-day history (0.75 h)
2. Temporal role (0.75 h)
3. Citizen role (1 h)
4. Hydraulic role (0.5 h)
5. DS fusion + policy layer (1 h)
6. Ranker + crew assignment + fallback (0.75 h)
7. Templates in English and Bangla (0.5 h)

Validate against `ground_truth_tag` and `holdout_injection.csv` offline only. The remaining ~1.75 h of this track's time goes to tests and to the scenario replay CLI.
