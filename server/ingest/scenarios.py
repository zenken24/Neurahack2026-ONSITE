"""Scenario helpers owned by A. Scenario C: apply feed status + flag-only metric overlay."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd


def apply_feed_status(metrics: pd.DataFrame, status_json: str | Path | dict) -> tuple[pd.DataFrame, dict]:
    """Scenario C. Overlay rows carry flags but no values: keep each DMA's LAST KNOWN values, set the
    flags, and keep the ORIGINAL observation timestamp in `observed_ts` (the overlay `ts` is when the
    flags apply). Returns (metrics with overlay rows appended, {dma_id: {feed_status, last_live_at}})."""
    d = status_json if isinstance(status_json, dict) else json.loads(Path(status_json).read_text())
    feed = {s['dma_id']: {'feed_status': s['feed_status'], 'last_live_at': s['last_live_at'],
                          'sensor_id': s.get('sensor_id')} for s in d.get('sensors', [])}
    out = [metrics]
    for o in d.get('dma_metric_overlay', []):
        hist = metrics[metrics['dma_id'] == o['dma_id']].sort_values('ts')
        if hist.empty:
            continue
        last = hist.iloc[-1].copy()
        last['ts'] = pd.to_datetime(o['ts'], utc=True)       # when the flags apply
        last['data_quality_flags'] = sorted(set(o['data_quality_flags']))
        last['observed_ts'] = hist.iloc[-1]['observed_ts']      # original observation time kept
        out.append(pd.DataFrame([last]))
    return pd.concat(out, ignore_index=True), feed
