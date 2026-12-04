# CONTRACT.md: Shapes shared by A (intelligence) and B (platform)

> This file is shared. Change it only with a line in `docs/DECISIONS.md`, and tell your partner first.
> Python shapes live in `server/models.py` (shared). Until that file exists, the source of truth for `RoleOutput` is the dataclass in `server/intel/reports.py`.

---

## a) Internal (Python)

### Clock: `as_of`
- Every role and `rank()` takes **`as_of`**: the **scenario/replay clock** (a tz-aware UTC timestamp). It is **never `datetime.now()`**: the Data_Pack is from 2025 (for example, Scenario B runs at `2025-12-01T17:18:00Z` and Scenario C at `2025-12-01T18:00:00Z`).
- Windows ("last 6 h"), freshness ("pressure stale for 45 min"), and work-order age are all measured against `as_of`.
- Scenario replay moves the clock forward. The API keeps the current `as_of` in its state.

### `RoleOutput` (exactly as in `server/intel/reports.py`)
```python
@dataclass
class Evidence:
    field: str
    value: object
    baseline: object = None
    source_ts: str | None = None

@dataclass
class RoleOutput:
    role: str                 # 'temporal' | 'hydraulic' | 'reports' | 'impact'
    dma_id: str
    score: float              # 0..1
    confidence: float         # 0..1
    evidence: list = field(default_factory=list)   # [{field, value, baseline, source_ts}]
    status: str = 'ok'        # ok | degraded | down
    flags: list = field(default_factory=list)
    version: str = ROLE_VERSION                   # e.g. 'reports-v1.0'

    def to_dict(self): return asdict(self)
```
JSON form:
```json
{"role": "reports", "dma_id": "DMA-DHN-003", "score": 0.469, "confidence": 0.5,
 "evidence": [{"field": "unique_reports_6h", "value": 6, "baseline": 0.08, "source_ts": "2025-12-01T17:18:00+00:00"}],
 "status": "ok", "flags": ["viral_suspect", "verification_first"], "version": "reports-v1.0"}
```

### Entry point A gives to B
```python
intel.rank(state, as_of) -> list[QueueItem]
```
- `state` holds the ingested tables (dma_master, dma_metrics + generated history, citizen_reports, work_orders, pressure_events, critical_sites, crews, landmark_gazetteer, boundaries, feed status) plus the set of roles that are switched off by `/admin/fail/{role}`.
- It returns the queue sorted by `rank` (1 = investigate first), with `QueueItem`s shaped as described below.

### Role 3: `run_reports_role(reports, gazetteer, dma_master, boundaries=None, as_of=None, window_h=6) -> dict`
| Key | Type | Meaning |
|---|---|---|
| `role_outputs` | `list[RoleOutput dict]` | one per DMA in dma_master (score 0 and conf 0.5 when there are no reports) |
| `annotated` | `list[dict]` | one per valid report: `report_id, ts, channel, language, detected_lang, lang_label_mismatch, dma_id, dma_method (hint\|gazetteer_text\|gazetteer_landmark\|geo\|unresolved), dma_conf, issue, issue_method (lexicon\|tfidf_prototype\|none), canonical_id, is_duplicate, text_redacted` |
| `review` | `list[{report_id, reasons[], dma_id}]` | unmapped, ambiguous or conflicting reports (e.g. `ambiguous_place:mirpur`, `hint_conflicts_geo:…`, `no_location_match`) |
| `rejected` | `list[{report_id, reason}]` | rows that failed validation |
| `alerts_bn` | `dict[dma_id, str]` | Bangla alert sentence; cites computed evidence fields only |
| `as_of` | `str` (ISO) | clock used; defaults to the latest report ts if `as_of=None`. **Note:** the empty-input path currently leaves this key out |
| `version` | `str` | `ROLE_VERSION` (`reports-v1.0`) |

### Role 1: `run_temporal_role(metrics, dma_ids=None, as_of=None) -> dict`
Returns `{role_outputs: RoleOutput[] (one per DMA), patterns: {dma_id: [pattern]}, as_of, version}`. `metrics` comes from `server.ingest.history.load_all_metrics()` (original + generated rows; `observed_ts` = when the reading was really taken, `ts` = when the row applies). Pattern names (also in `flags` as `pattern:<name>`): `night_flow_uplift`, `apparent_loss_widening`, `billing_artifact`, `demand_surge`. Evidence fields include `night_flow_uplift_pct`, `night_flow_cusum_7d`, `apparent_loss_ratio`, `excess_loss_kl_day_est`, `baseline_days`, `observation_age_h`. Stale/estimated data → `status=degraded`, confidence ≤ 0.45.

### Ingest: `server.ingest.validate.ingest_source(source, df, dma_ids, partial=False)`
Sources: `dma_metrics`, `work_orders`, `pressure_events`. Returns `{accepted, rejected[{row, reason}], rows, labels}`; `api_result()` gives the exact `POST /ingest/{source}` body. `labels` (ground_truth_tag) is for offline validation only.

### Fusion, `rank()` and replay (A, T4–T6)
- `from server import intel; intel.rank(state, as_of)` -> `QueueItem[]`. `state` may be an `intel.State` (`intel.load_state()`), or any object (the platform's): it then uses `state.intel_state` if set, else a cached base State, plus `state.extra_reports` (CSV paths), and `state.disabled` / `state.failed_roles` (set of role names, the `/admin/fail` switches).
- Replay: `st, as_of = intel.apply_scenario(intel.load_state(), 'a'..'e')` returns a NEW state and the scenario clock (`SCENARIO_CLOCK`). Scenario E also appends the work-order merge (status change, closure time, resolution code, notes, preserved owner) to `state.audit`; B copies it into the case audit.
- `intel.rank_detail(state, as_of)` -> `{queue, roles (role -> dma_id -> RoleOutput), extra (reports result incl. annotated rows, impact details), as_of, audit}` for `GET /dma/{id}`.
- **Additive fields (B may ignore):** `QueueItem.explanation` = `{pattern, evidence[], impact, next_step, caveat[], alternatives_considered[], human_must_decide, belief, plausibility, conflict_K}`.
- `factors` keys: `belief, plausibility, uncertainty, conflict_K, rules_fired, confidence_label (high|medium|low), action_kind, queue_state, crew_suggestion, pressure_sensor, ranker (ahp|fallback), exposure{}, mass{role: {raw, reliability, discounted}}`, plus evidence-derived numbers (`night_flow_uplift_pct`, `wo_id`, `wo_age_days`, `unique_reports_6h`, ...).
- `queue_state`: `dispatchable` (a SUGGESTED crew in `crew_suggestion`; a human assigns) | `queued - capacity` | `queued - no crew on shift` | `queued - no crew of this type` | `review_first` | `no_crew_action`.
- `freshness.pressure_status` stays `live|stale|offline`. A DMA with **no pressure sensor** is shown as `offline` with `last_live_at: null`, `factors.pressure_sensor=false` and a caveat (rule F9, confidence capped at 0.49).
- Rules: F1 reports vs flat metrics, F2 stale/offline, F3 billing artefact, F4 agreement, F5 multi-cause, F6 role down, F7 confidence < 0.5 -> review, F8 crew slots, F9 no pressure sensor.

---

## b) HTTP API (FastAPI, owner B)

Every response body that carries ranking data includes `model_version` and `policy_version`. Every response also has headers `X-Model-Version`, `X-Policy-Version`, `X-As-Of` and `X-Queue-Source` (`intel` | `snapshot` = model down, last good ranking | `mock` = intel unavailable).

| Method | Path | Returns |
|---|---|---|
| GET  | `/queue` | `QueueItem[]` |
| GET  | `/dma/{id}` | DMA detail + all role outputs (`RoleOutput[]`) + timeline (metrics, pressure events, WOs, reports over time) |
| GET  | `/dma/{id}/reports` | annotated reports for that DMA (dedup groups by `canonical_id`, `detected_lang` vs `language`, review reasons) |
| POST | `/ingest/{source}` (source = dma_metrics \| work_orders \| pressure_events \| citizen_reports; body text/csv or JSON array) | `{accepted: int, rejected: [{row, reason}]}`; bad rows are logged (with text redacted) |
| POST | `/scenarios/{a..e}/replay` | applies that scenario's bundle, moves `as_of`, and re-ranks; returns the new queue |
| GET  | `/cases` | `Case[]` |
| POST | `/cases` | create a `Case` (from a queue item) |
| POST | `/cases/{id}/transition` | body `{to, actor, note, assigned_to?}` → updated `Case`; an illegal transition returns 409 |
| GET  | `/cases/{id}/audit` | `audit[]` |
| GET  | `/crews` | rows of `crews.csv` (for the assign dropdown; human choice only, never auto-dispatch) |
| GET  | `/map` | `{dmas[{dma_id, name, lat, lon, rank, score, confidence, review_required, pressure_status}], boundaries (GeoJSON), sites[], as_of}` |
| POST | `/scenarios/reset` | back to the baseline state and clock |
| GET  | `/cases/export.csv` | case audit export (one row per audit entry) |
| GET  | `/admin/fail` | `{roles_down[], model_down, db_down, queue_source}` |
| GET  | `/health` | per-component status: api, db, ingest feeds, each role |
| GET  | `/metrics` | Prometheus text format |
| POST | `/admin/fail/{target}?on=true\|false` | target = a role (fused around, gap in `roles_missing`), `model` (rank() down → last good snapshot, all `review_required`), or `db` (cases read-only from cache, writes 503). Needs `X-Admin-Token` only if `ADMIN_TOKEN` is set |

### `QueueItem`
```jsonc
{
  "rank": 1,
  "dma_id": "DMA-GUL-014",
  "score": 0.0,                       // 0..1 fused priority
  "confidence": 0.0,                  // 0..1 fused confidence
  "review_required": false,
  "patterns": [{"type": "night_flow_uplift", "evidence": [/* Evidence */]}],
  "role_scores": {"temporal": 0.0, "hydraulic": 0.0, "reports": 0.0, "impact": 0.0},   // null when that role is missing
  "roles_missing": [],                // e.g. ["temporal"] when that role is down
  "factors": {},                      // explicit ranking factors, e.g. {"night_flow_uplift_pct": 18.1, "wo_age_days": 13.4}
  "impact": {"nrw_band_kl_day": [low, high], "critical_sites_400m": [{"site_id", "name", "site_type", "distance_m"}]},
  "next_step": "string",
  "caveats": ["string"],
  "freshness": {"pressure_status": "live|stale|offline", "last_live_at": "ISO"},
  "rank_frozen_at": "ISO | null",     // set when the rank uses frozen/stale inputs
  "model_version": "string",
  "policy_version": "string",
  "alert_bn": "string"
}
```

### `Case`
```jsonc
{
  "case_id": "CASE-0001",
  "dma_id": "DMA-GUL-014",
  "owner": "string",                  // the human who owns the case (e.g. control-room coordinator)
  "assigned_to": "string | null",     // crew_id or assignee_role
  "status": "open|assigned|acknowledged|in_progress|escalated|resolved|closed",
  "next_step": "string",
  "audit": [{"ts": "ISO", "actor": "string", "action": "string", "from": "status", "to": "status", "note": "string"}]
}
```
Transitions: `open → assigned → acknowledged → in_progress → resolved → closed`, plus `escalated` from any non-closed state. There is no automatic dispatch: every transition needs a human `actor`.

---

## Mock data: `web/mock.json`
Three `QueueItem`s that B can build against before `rank()` ships:
- **DMA-GUL-014**: normal high rank. Metric numbers come from `samples/dma_metrics.csv` (night flow 21.5 vs 18.2), `work_orders.csv` (WO-8831) and `critical_sites.csv`.
- **DMA-DHN-003**: `review_required` (Scenario B). The `reports` role output and `alert_bn` are **copied verbatim** from `python -m server.intel.reports Data_Pack/scenarios/scenario_b_report_flood/citizen_reports_burst.csv` (as_of `2025-12-01T17:18:00Z`).
- **DMA-MDP-007**: degraded (Scenario C: pressure offline since `2025-12-01T10:05:00Z`).

The temporal, hydraulic and impact scores, the fused score/confidence and the NRW bands in the mock are **placeholders** until roles 1, 2 and 4 and fusion exist.
