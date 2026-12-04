# DATA_NOTE.md: data augmentation, assumptions, limitations

## What we generated
- `data/dma_metrics_generated.csv`: **28 daily rows per DMA (8 DMAs, 224 rows), `generated=true`**, ending the day before each DMA's first real row. Produced by `python -m server.ingest.history` (seed 2026, reproducible).
- `data/validation_episodes.csv`: 60 synthetic labelled episodes (12 each: normal, physical_leak, billing_artifact, demand_surge, leak_plus_heat), each = 28 normal days + 1 test day. **Offline measurement only**, never part of the live queue.
- `Data_Pack/` originals are untouched. Original rows have `generated=false`.

## How a generated row is made
Anchored on the DMA's first observed day: metered consumption with a small weekly shape and ~0.6% noise; inflow = metered / (1 − steady apparent-loss ratio, ±6%); night flow = first observed value ±1.2%, kept below `inflow/24` (README rule). All generated rows are `ok`, so the baseline is clean.

## Assumptions
- The first observed day of each DMA is "normal". For GUL-014 and MDP-007 this holds (the leak starts later); for DHN-003 the billing batch is on day 3.
- Baselines use a robust median + MAD (MAD floored at 2% of the median, because generated series are smooth).
- Rows flagged `stale`, `estimated`, `interpolated` or `billing_batch` are excluded from baselines.

## Ingest rules (schema-driven, `server/ingest/validate.py`)
- `data_quality_flags` pipe string → array; literal `null` / empty / `nan` = missing (e.g. `assignee_role`).
- Rejected with reason (and logged): invalid timestamp, negative or non-numeric value, DMA id not in `dma_master`, unknown flag, missing required field, duplicate `(dma_id, ts)`. `invalid_ingest.csv` yields 6 rejects.
- **Extension (documented):** `partial=True` for `holdout_injection.csv`, which has no metered/inflow columns: only `dma_id`, `ts`, `night_flow_kl_h` are required. The temporal role then flags `no_flow_data` and caps confidence at 0.6.
- Scenario C overlay rows carry flags only: the last known values are kept, flags set, and the original observation time stays in `observed_ts`.
- `ground_truth_tag` is split into a separate `labels` frame and is never passed to a role.

## Limitations (honest)
- The history is synthetic and drawn from the same family the detector assumes, so the **60/60 episode separation is an upper bound**, not a field accuracy. The real checks are the Data_Pack cases (GUL-014, MDP-007, JTR-002, DHN-003, BRD-005 vs UTT-011).
- Daily data cannot see intra-day patterns or distinguish a leak from a night-time industrial user.
- Night-flow-based excess loss (`excess_loss_kl_day_est` = Δnight flow × 24) is a rough estimate, not a measured loss.
- No pipe topology, so nothing here locates a leak; it only says a DMA shows an unusual pattern that needs verification.

## Model parameters set by hand (T4-T6)
- Hydraulic score = 0.40 pressure event + 0.40 work order + 0.20 inflow-vs-metered gap; nominal pressure 150 kPa (assumption: the three sample events are 128-155 kPa); work-order age saturates at 14 days. Not fitted: there are only 3 pressure events and 4 work orders, so any learned weight would be fiction.
- Fusion mass tables (`server/intel/fusion.py`): temporal L = min(0.95, 1.6 x score); billing artefact -> N 0.8; clean baseline -> N = 0.75 x (1 - score); demand surge only -> N 0.5; hydraulic L = min(0.9, 1.4 x score), N only for a confirmed repair (0.6); reports L = min(0.8, 1.2 x score), no reports = vacuous. These are judgement calls, documented, and tested through relationships (order, caps, review flags), not exact decimals.
- AHP importance levels belief 5 : excess loss 3 : critical sites 2.5 : SLA 2 : population 1 (consistency ratio < 0.1, tested).
- Crew assignment is a suggestion for a human; only `CREW-N1` is available at the 2025-12-01 evening clock, with 2 slots.
- Limitation: sensors exist for only 4 of 8 DMAs, so the other four always show capped confidence (rule F9).
