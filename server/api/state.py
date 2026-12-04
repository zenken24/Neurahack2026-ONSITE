"""Platform state (T7): scenario clock, queue source, DMA detail. Read-only access to Data_Pack.

Queue source: `server.intel.rank(state, as_of)` once A ships it, else `web/mock.json` (CONTRACT.md).
Either way the last good queue is kept as a snapshot (used later for the DB/model-down fallback).
"""
from __future__ import annotations

import csv
import json
import logging
import os
import threading

import pandas as pd

from .logs import log_event
from .models import QueueItem

log = logging.getLogger('nrw.api')

DATA_PACK = os.environ.get('NRW_DATA_PACK', 'Data_Pack')
MOCK_PATH = os.environ.get('NRW_MOCK_QUEUE', 'web/mock.json')
DEFAULT_AS_OF = os.environ.get('NRW_AS_OF', '2025-12-01T18:00:00Z')   # scenario clock, never wall clock
SCENARIO_B_BURST = f'{DATA_PACK}/scenarios/scenario_b_report_flood/citizen_reports_burst.csv'
ROLES = ('temporal', 'hydraulic', 'reports', 'impact')


def _read_csv(name: str) -> list[dict]:
    path = f'{DATA_PACK}/samples/{name}'
    with open(path, newline='', encoding='utf-8') as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r.pop('ground_truth_tag', None)       # validation-only column: never served or ranked on (R52)
        for k, v in r.items():
            if v in ('', 'null'):
                r[k] = None
    return rows


class PlatformState:
    def __init__(self):
        self.as_of = pd.Timestamp(DEFAULT_AS_OF)
        self.lock = threading.Lock()
        self.master = {r['dma_id']: r for r in _read_csv('dma_master.csv')}
        self.metrics = _read_csv('dma_metrics.csv')
        self.pressure = _read_csv('pressure_events.csv')
        self.work_orders = _read_csv('work_orders.csv')
        self.sites = _read_csv('critical_sites.csv')
        self.crews = _read_csv('crews.csv')
        self.extra_reports = [SCENARIO_B_BURST] if os.path.exists(SCENARIO_B_BURST) else []   # mock = Scenario B state
        self._reports = None
        self._queue: list[dict] = []
        self.queue_source = 'none'
        self.refresh()

    # ------------------------------------------------------------------ queue
    def refresh(self):
        """Recompute the queue. Falls back to the mock (and then the last snapshot) if intel is not ready."""
        items, source = None, None
        try:
            from server import intel
            if hasattr(intel, 'rank'):
                items, source = [i if isinstance(i, dict) else i.model_dump(by_alias=True) if hasattr(i, 'model_dump')
                                 else dict(i.__dict__) for i in intel.rank(self, self.as_of)], 'intel'
        except Exception as e:                       # role/model failure must not take the API down
            log_event('rank_failed', error=repr(e))
        if items is None:
            with open(MOCK_PATH, encoding='utf-8') as f:
                items, source = json.load(f), 'mock'
        items = [QueueItem.model_validate(i).model_dump() for i in items]
        items.sort(key=lambda i: i['rank'])
        with self.lock:
            self._queue, self.queue_source = items, source
        log_event('queue_refreshed', source=source, n=len(items), as_of=self.as_of.isoformat())

    def queue(self) -> list[dict]:
        with self.lock:
            return list(self._queue)

    def queue_item(self, dma_id: str) -> dict | None:
        return next((i for i in self.queue() if i['dma_id'] == dma_id), None)

    # ------------------------------------------------------------------ role 3 (real, from A's module)
    def reports(self) -> dict:
        if self._reports is None:
            from server.intel.reports import load_pack, run_reports_role
            rep, gaz, master, geo = load_pack(DATA_PACK, extra_reports=self.extra_reports)
            self._reports = run_reports_role(rep, gaz, master, geo, as_of=self.as_of)
        return self._reports

    # ------------------------------------------------------------------ DMA detail
    def role_outputs(self, dma_id: str) -> list[dict]:
        """Real reports role; the other roles are placeholders derived from the queue item until A ships them."""
        out = []
        item = self.queue_item(dma_id)
        try:
            out.append(next(o for o in self.reports()['role_outputs'] if o['dma_id'] == dma_id))
        except Exception as e:
            log_event('role_failed', role='reports', error=repr(e))
            out.append({'role': 'reports', 'dma_id': dma_id, 'score': 0.0, 'confidence': 0.0, 'evidence': [],
                        'status': 'down', 'flags': [], 'version': 'n/a'})
        if item and self.queue_source == 'mock':
            for role in ('temporal', 'hydraulic', 'impact'):
                s = item['role_scores'].get(role)
                out.append({'role': role, 'dma_id': dma_id, 'score': s or 0.0, 'confidence': item['confidence'],
                            'evidence': [], 'status': 'down' if s is None else
                            ('degraded' if role == 'hydraulic' and item['freshness']['pressure_status'] != 'live' else 'ok'),
                            'flags': ['placeholder'], 'version': item['model_version']})
        return out

    def timeline(self, dma_id: str) -> dict:
        by = lambda rows: [r for r in rows if r['dma_id'] == dma_id]
        metrics = sorted(by(self.metrics), key=lambda r: r['ts'])
        for m in metrics:
            m['data_quality_flags'] = (m.get('data_quality_flags') or 'ok').split('|')
        ann = [r for r in self.reports()['annotated'] if r['dma_id'] == dma_id] if self._safe_reports() else []
        return {
            'metrics': metrics,
            'pressure_events': sorted(by(self.pressure), key=lambda r: r['ts_start']),
            'work_orders': by(self.work_orders),
            'reports': [{'ts': r['ts'], 'report_id': r['report_id'], 'channel': r['channel'],
                         'is_duplicate': r['is_duplicate']} for r in sorted(ann, key=lambda r: r['ts'])],
        }

    def _safe_reports(self) -> bool:
        try:
            self.reports()
            return True
        except Exception as e:
            log_event('role_failed', role='reports', error=repr(e))
            return False

    def dma_reports(self, dma_id: str) -> dict:
        res = self.reports()
        ann = [r for r in res['annotated'] if r['dma_id'] == dma_id]
        groups: dict[str, list[str]] = {}
        for r in ann:
            groups.setdefault(r['canonical_id'], []).append(r['report_id'])
        return {
            'dma_id': dma_id,
            'as_of': res.get('as_of'),
            'version': res.get('version'),
            'reports': ann,
            'dedup_groups': [{'canonical_id': k, 'report_ids': v, 'size': len(v)} for k, v in groups.items()],
            'review': [r for r in res['review'] if r['dma_id'] == dma_id],
            'alert_bn': res['alerts_bn'].get(dma_id, ''),
        }

    def critical_sites(self, dma_id: str) -> list[dict]:
        return [s for s in self.sites if s['dma_id'] == dma_id]
