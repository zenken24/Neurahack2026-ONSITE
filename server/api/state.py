"""Platform state (T10): A's intel State + scenario clock + served queue snapshot + resilience switches.

Queue source, in order:
  intel     intel.rank_detail(self, as_of) succeeded (normal)
  snapshot  rank failed (model down / bad output): the LAST GOOD ranking, every item review_required + caveat
  mock      intel could not even load: web/mock.json, every item review_required (never presented as real)
GET /queue serves the cached result; it is recomputed on startup, replay, ingest and admin toggles.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import threading
import time

import pandas as pd

from .logs import log_event
from .models import QueueItem
from . import obs

log = logging.getLogger('nrw.api')

MOCK_PATH = os.environ.get('NRW_MOCK_QUEUE', 'web/mock.json')
DEFAULT_AS_OF = os.environ.get('NRW_AS_OF', '2025-12-01T18:00:00Z')   # scenario clock, never wall clock
ROLES = ('temporal', 'hydraulic', 'reports', 'impact')
FAIL_TARGETS = set(ROLES) | {'model', 'db'}
INGEST_SOURCES = ('dma_metrics', 'work_orders', 'pressure_events', 'citizen_reports')
MAX_INGEST_ROWS = 10_000


def _iso(v):
    if v is None or (isinstance(v, float) and pd.isna(v)) or v is pd.NaT:
        return None
    if isinstance(v, pd.Timestamp):
        return None if pd.isna(v) else v.isoformat().replace('+00:00', 'Z')
    if hasattr(v, 'item'):
        return v.item()
    return v


def _records(df: pd.DataFrame) -> list[dict]:
    df = df.drop(columns=[c for c in ('ground_truth_tag',) if c in df.columns])   # validation-only (R52)
    return [{k: _iso(v) for k, v in r.items()} for r in df.to_dict('records')]


class PlatformState:
    def __init__(self):
        self.lock = threading.RLock()
        self.as_of = pd.Timestamp(DEFAULT_AS_OF)
        self.disabled: set[str] = set()          # read by intel._engine (A): roles switched off
        self.model_down = False                  # /admin/fail/model: whole rank() unavailable
        self.extra_reports: list[str] = []       # baseline only; Scenario B adds its burst via replay
        self.scenarios: list[str] = []
        self.detail: dict | None = None          # last GOOD rank_detail
        self.detail_at: str | None = None
        self._queue: list[dict] = []
        self.queue_source = 'none'
        self.last_error: str | None = None
        try:
            from server import intel
            self.base = intel.load_state()
            self.intel_state = self.base
        except Exception as e:                   # intel cannot load at all -> mock, clearly labelled
            log.exception('intel load_state failed')
            self.base = self.intel_state = None
            self.last_error = repr(e)
        self.refresh()

    # ------------------------------------------------------------------ queue
    def refresh(self):
        with self.lock:
            try:
                if self.intel_state is None:
                    raise RuntimeError(f'intel state unavailable: {self.last_error}')
                if self.model_down:
                    raise RuntimeError('model service unavailable (simulated via /admin/fail/model)')
                from server import intel
                t = time.perf_counter()
                d = intel.rank_detail(self, self.as_of)
                obs.RANK_SECONDS.observe(time.perf_counter() - t)
                for i in d['queue']:
                    QueueItem.model_validate(i)               # contract check; any failure -> fallback
                self.detail, self.detail_at = d, d['as_of']
                self._queue, self.queue_source, self.last_error = d['queue'], 'intel', None
                for i in d['queue']:
                    for r in i['factors'].get('rules_fired', []):
                        obs.FUSION_RULES.labels(r).inc()
            except Exception as e:
                obs.RANK_FAILURES.inc()
                self.last_error = repr(e)
                log.error(json.dumps({'event': 'rank_failed', 'error': repr(e), 'fallback':
                                      'snapshot' if self.detail else 'mock'}))
                self._queue, self.queue_source = self._fallback(str(e))
            self._update_gauges()
            log_event('queue_refreshed', source=self.queue_source, n=len(self._queue), as_of=self.as_of.isoformat(),
                      scenarios=self.scenarios, disabled=sorted(self.disabled), model_down=self.model_down)

    def _fallback(self, why: str) -> tuple[list[dict], str]:
        if self.detail:
            items, src = copy.deepcopy(self.detail['queue']), 'snapshot'
            msg = f'Model service unavailable: showing last good ranking from {self.detail_at}; manual review required'
        else:
            with open(MOCK_PATH, encoding='utf-8') as f:
                items, src = json.load(f), 'mock'
            msg = 'Intelligence unavailable: DEMO MOCK DATA, not real readings; manual review required'
        for i in items:
            i['review_required'] = True
            i['caveats'] = [msg] + list(i.get('caveats', []))
            i.setdefault('factors', {})['ranker'] = src
            if 'queue_state' in i['factors']:
                i['factors']['queue_state'] = 'review_first'
        return items, src

    def _update_gauges(self):
        q = self._queue
        obs.QUEUE_ITEMS.set(len(q))
        obs.QUEUE_REVIEW.set(sum(1 for i in q if i['review_required']))
        for s in ('intel', 'snapshot', 'mock'):
            obs.QUEUE_SOURCE.labels(s).set(1 if s == self.queue_source else 0)
        for r in ROLES:
            obs.ROLE_UP.labels(r).set(0 if (r in self.disabled or self.queue_source != 'intel') else 1)
        obs.FEED_NOT_LIVE.set(sum(1 for i in q if i['freshness']['pressure_status'] != 'live'))

    def queue(self) -> list[dict]:
        with self.lock:
            return list(self._queue)

    def queue_item(self, dma_id: str) -> dict | None:
        return next((i for i in self.queue() if i['dma_id'] == dma_id), None)

    # ------------------------------------------------------------------ replay / ingest / toggles
    def replay(self, letter: str) -> dict:
        from server import intel
        with self.lock:
            if self.intel_state is None:
                raise RuntimeError('intel state unavailable')
            n_audit = len(self.intel_state.audit)
            st, clock = intel.apply_scenario(self.intel_state, letter)     # never mutates the input
            self.intel_state, self.as_of = st, pd.Timestamp(clock)
            self.scenarios.append(letter)
            new_audit = list(st.audit[n_audit:])
            self.refresh()
        obs.SCENARIO_REPLAYS.labels(letter).inc()
        log_event('scenario_replayed', scenario=letter, as_of=clock, scenarios=self.scenarios)
        return {'scenario': letter, 'as_of': self.as_of.isoformat(), 'scenarios_applied': list(self.scenarios),
                'data_audit': new_audit, 'queue_source': self.queue_source}

    def reset(self):
        with self.lock:
            self.intel_state, self.as_of, self.scenarios = self.base, pd.Timestamp(DEFAULT_AS_OF), []
            self.refresh()
        log_event('scenario_reset')

    def set_fail(self, target: str, on: bool):
        with self.lock:
            if target == 'model':
                self.model_down = on
            elif target in ROLES:
                (self.disabled.add if on else self.disabled.discard)(target)
            self.refresh()

    def ingest(self, source: str, df: pd.DataFrame) -> dict:
        from server.ingest.validate import ingest_source
        from server.intel.reports import validate_reports
        with self.lock:
            if self.intel_state is None:
                raise RuntimeError('intel state unavailable')
            st = self.intel_state.copy()
            ids = set(st.master['dma_id'])
            if source == 'citizen_reports':
                raw = df.astype(str)
                valid, rej = validate_reports(raw, ids)
                pos = {}
                for i, rid in enumerate(raw.get('report_id', pd.Series(dtype=str))):
                    pos.setdefault(rid, []).append(i)
                rejected = [{'row': (pos.get(r['report_id']) or [None]).pop(0) if r['report_id'] in pos else None,
                             'reason': r['reason']} for r in rej]
                keep = raw[raw['report_id'].isin(set(valid['report_id']))].drop_duplicates('report_id')
                keep = keep[~keep['report_id'].isin(set(st.reports['report_id']))]
                st.reports = pd.concat([st.reports, keep], ignore_index=True)
                accepted = len(valid)
            else:
                res = ingest_source(source, df, ids)
                rows, rejected, accepted = res['rows'], res['rejected'], res['accepted']
                if len(rows):
                    if source == 'dma_metrics':
                        for c in ('metered_consumption_kl', 'night_flow_kl_h', 'inflow_kl'):
                            rows[c] = pd.to_numeric(rows[c], errors='coerce').astype('float64')
                        st.metrics = (pd.concat([st.metrics, rows], ignore_index=True)
                                      .sort_values(['dma_id', 'ts']).reset_index(drop=True))
                    else:
                        key, attr = ('wo_id', 'work_orders') if source == 'work_orders' else ('event_id', 'pressure_events')
                        old = getattr(st, attr)
                        setattr(st, attr, pd.concat([old[~old[key].isin(set(rows[key]))], rows], ignore_index=True))
            st.rejected = list(st.rejected) + [{'source': source, **r} for r in rejected]
            self.intel_state = st
            if accepted:
                self.refresh()
        obs.INGEST_ROWS.labels(source, 'accepted').inc(accepted)
        obs.INGEST_ROWS.labels(source, 'rejected').inc(len(rejected))
        log_event('ingest', source=source, accepted=accepted, rejected=len(rejected),
                  reasons=sorted({r['reason'] for r in rejected})[:10])
        return {'accepted': accepted, 'rejected': rejected}

    # ------------------------------------------------------------------ reads for /dma, /map, /crews
    @property
    def master(self) -> dict:
        if self.intel_state is None:
            return {}
        return {r['dma_id']: r for r in _records(self.intel_state.master)}

    def role_outputs(self, dma_id: str) -> list[dict]:
        if not self.detail:
            return []
        out = []
        for role in ROLES:
            o = (self.detail['roles'].get(role) or {}).get(dma_id)
            if o is not None:
                o = dict(o)
                if role in self.disabled or self.queue_source != 'intel':
                    o['status'] = 'down' if role in self.disabled else o['status']
                out.append(o)
        return out

    def timeline(self, dma_id: str) -> dict:
        st = self.intel_state
        if st is None:
            return {'metrics': [], 'pressure_events': [], 'work_orders': [], 'reports': []}
        m = st.metrics[st.metrics['dma_id'] == dma_id].sort_values('ts')
        metrics = _records(m)
        for r in metrics:
            f = r.get('data_quality_flags')
            r['data_quality_flags'] = list(f) if isinstance(f, (list, tuple)) else (str(f or 'ok')).split('|')
        rep = self._reports_result()
        ann = [r for r in (rep or {}).get('annotated', []) if r['dma_id'] == dma_id]
        return {
            'metrics': metrics,
            'pressure_events': _records(st.pressure_events[st.pressure_events['dma_id'] == dma_id].sort_values('ts_start')),
            'work_orders': _records(st.work_orders[st.work_orders['dma_id'] == dma_id]),
            'reports': [{'ts': r['ts'], 'report_id': r['report_id'], 'channel': r['channel'],
                         'is_duplicate': r['is_duplicate']} for r in sorted(ann, key=lambda r: r['ts'])],
        }

    def _reports_result(self) -> dict | None:
        return (self.detail or {}).get('extra', {}).get('reports') if self.detail else None

    def dma_reports(self, dma_id: str) -> dict:
        res = self._reports_result()
        if res is None:
            raise RuntimeError('reports role output unavailable')
        ann = [r for r in res['annotated'] if r['dma_id'] == dma_id]
        groups: dict[str, list[str]] = {}
        for r in ann:
            groups.setdefault(r['canonical_id'], []).append(r['report_id'])
        return {
            'dma_id': dma_id, 'as_of': res.get('as_of'), 'version': res.get('version'),
            'reports': ann,
            'dedup_groups': [{'canonical_id': k, 'report_ids': v, 'size': len(v)} for k, v in groups.items()],
            'review': [r for r in res['review'] if r['dma_id'] == dma_id],
            'alert_bn': res['alerts_bn'].get(dma_id, ''),
        }

    def critical_sites(self, dma_id: str) -> list[dict]:
        st = self.intel_state
        return [] if st is None else _records(st.sites[st.sites['dma_id'] == dma_id])

    def crews(self) -> list[dict]:
        return [] if self.intel_state is None else _records(self.intel_state.crews)

    def map_data(self) -> dict:
        st = self.intel_state
        if st is None:
            return {'dmas': [], 'boundaries': {'type': 'FeatureCollection', 'features': []}, 'sites': []}
        q = {i['dma_id']: i for i in self.queue()}
        dmas = []
        for r in _records(st.master):
            i = q.get(r['dma_id'])
            dmas.append({'dma_id': r['dma_id'], 'name': r['name'], 'lat': r['centroid_lat'], 'lon': r['centroid_lon'],
                         'rank': i and i['rank'], 'score': i and i['score'], 'confidence': i and i['confidence'],
                         'review_required': bool(i and i['review_required']),
                         'pressure_status': i and i['freshness']['pressure_status']})
        sites = _records(st.sites.drop_duplicates('site_id'))
        return {'dmas': dmas, 'boundaries': st.boundaries, 'sites': sites, 'as_of': self.as_of.isoformat()}
