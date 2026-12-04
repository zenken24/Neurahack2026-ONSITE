"""T1 - Ingest + validation, driven by Data_Pack/schemas/*.schema.json.

Every ingest returns the contract shape  {accepted, rejected[{row, reason}], rows}.
Bad rows are rejected AND logged (never silently dropped). Free text is not logged here.

Handled data quirks (PDF section 12):
  - data_quality_flags: pipe-separated string in CSV -> list (schema says array)
  - literal 'null' / '' / 'nan' are missing values (work_orders.assignee_role = 'null')
  - invalid timestamps, negative or non-numeric values, unknown DMA ids, unknown flags
ground_truth_tag is split off into a separate `labels` frame (validation only, never to roles).
"""
from __future__ import annotations

import json
import logging
import math
from pathlib import Path

import pandas as pd

log = logging.getLogger('ingest')
SCHEMA_DIR = Path(__file__).resolve().parents[2] / 'Data_Pack' / 'schemas'
SOURCES = {'dma_metrics': 'dma_metrics', 'work_orders': 'work_orders', 'pressure_events': 'pressure_events'}
TS_FIELDS = {'dma_metrics': ['ts'], 'work_orders': ['opened_at', 'closed_at'],
             'pressure_events': ['ts_start', 'ts_end']}


def load_schema(source: str) -> dict:
    return json.loads((SCHEMA_DIR / f'{source}.schema.json').read_text())


def is_blank(v) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v)) or str(v).strip() in ('', 'null', 'nan', 'None', 'NaN')


def split_flags(v) -> list[str]:
    """CSV 'stale|estimated' (or already a list) -> ['stale','estimated']; blank -> ['ok']."""
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v if str(x).strip()] or ['ok']
    if is_blank(v):
        return ['ok']
    return [t.strip() for t in str(v).split('|') if t.strip()]


def _check_row(row: dict, schema: dict, source: str, dma_ids: set | None, required: list | None = None) -> tuple[dict | None, str | None]:
    props = schema['properties']
    required = schema.get('required', []) if required is None else required
    out = {}
    for name, spec in props.items():
        v = row.get(name)
        types = spec['type'] if isinstance(spec.get('type'), list) else [spec.get('type')]
        if name == 'data_quality_flags':
            flags = split_flags(v)
            bad = [f for f in flags if f not in spec['items']['enum']]
            if bad:
                return None, f'invalid data_quality_flags {bad}'
            out[name] = flags
            continue
        if is_blank(v):
            if name in required:
                return None, f'missing required field {name}'
            out[name] = None
            continue
        if name in TS_FIELDS[source]:
            t = pd.to_datetime(v, utc=True, errors='coerce')
            if pd.isna(t):
                return None, f'invalid timestamp in {name}'
            out[name] = t
        elif 'number' in types or 'integer' in types:
            try:
                x = float(v)
            except (TypeError, ValueError):
                return None, f'non-numeric {name}'
            if math.isnan(x) or math.isinf(x):
                return None, f'non-numeric {name}'
            if 'minimum' in spec and x < spec['minimum']:
                return None, f'{name} below minimum {spec["minimum"]}'
            out[name] = x
        elif 'enum' in spec:
            if v not in spec['enum']:
                return None, f'invalid {name} {v!r}'
            out[name] = v
        else:
            out[name] = str(v).strip()
    if 'dma_id' in out and dma_ids is not None and out['dma_id'] not in dma_ids:
        return None, f'unknown dma_id {out["dma_id"]}'
    return out, None


def ingest_source(source: str, df: pd.DataFrame, dma_ids: set | None = None, partial: bool = False) -> dict:
    """Validate a frame against its schema. partial=True (documented extension, used for
    holdout_injection.csv) only requires dma_id, ts and night_flow_kl_h for dma_metrics. Returns {accepted, rejected[{row, reason}], rows(DataFrame), labels}."""
    if source not in SOURCES:
        raise ValueError(f'unknown source {source!r}; expected one of {sorted(SOURCES)}')
    schema = load_schema(source)
    required = ['dma_id', 'ts', 'night_flow_kl_h'] if (partial and source == 'dma_metrics') else None
    rows, rejected, labels = [], [], []
    for i, rec in enumerate(df.to_dict('records')):
        ok, reason = _check_row(rec, schema, source, dma_ids, required)
        if reason:
            rejected.append({'row': i, 'reason': reason})
            log.warning('ingest reject source=%s row=%d reason=%s', source, i, reason)
            continue
        if source == 'dma_metrics':
            labels.append({'dma_id': ok['dma_id'], 'ts': ok['ts'], 'ground_truth_tag': ok.pop('ground_truth_tag', None)})
            ok.setdefault('inflow_kl', None)
            ok['generated'] = False
            ok['observed_ts'] = ok['ts']
        rows.append(ok)
    frame = pd.DataFrame(rows)
    if source == 'dma_metrics' and not frame.empty:
        # a repeated (dma_id, ts) is a duplicate observation: keep the first, reject the rest
        dup = frame.duplicated(['dma_id', 'ts'], keep='first')
        for idx in frame.index[dup]:
            rejected.append({'row': int(idx), 'reason': 'duplicate (dma_id, ts)'})
        frame = frame[~dup].reset_index(drop=True)
    return {'accepted': len(frame), 'rejected': rejected, 'rows': frame,
            'labels': pd.DataFrame(labels) if labels else pd.DataFrame(columns=['dma_id', 'ts', 'ground_truth_tag'])}


def ingest_csv(source: str, path: str | Path, dma_ids: set | None = None, partial: bool = False) -> dict:
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    return ingest_source(source, df, dma_ids, partial)


def api_result(res: dict) -> dict:
    """The POST /ingest/{source} body from CONTRACT.md."""
    return {'accepted': res['accepted'], 'rejected': res['rejected']}
