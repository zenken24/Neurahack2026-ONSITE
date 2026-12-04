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
