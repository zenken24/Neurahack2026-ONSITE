"""rank(state, as_of) -> list[QueueItem]   (CONTRACT.md; exported as server.intel.rank). The one entry point B calls.

Pipeline per call:  roles 1-3 -> impact exposure -> DS fusion + policy -> AHP priority -> sort -> crew suggestions.
`as_of` is the scenario/replay clock. Roles in state.disabled (POST /admin/fail/{role}) are 'down':
the rest are fused and the gap is surfaced in roles_missing. If the impact model is down the
fallback ranker (belief x exposure) is used and every item is flagged for manual review.
"""
from __future__ import annotations

import logging

import pandas as pd

from . import fusion, impact
from .explain import alert_bn, card
from .hydraulic import run_hydraulic_role
from .reports import RoleOutput, run_reports_role
from .state import State
from .temporal import run_temporal_role

MODEL_VERSION = 'intel-v1.0 (temporal-v1.0, hydraulic-v1.0, reports-v1.0, impact-v1.0)'
log = logging.getLogger('intel.rank')


def _down(role, dma_id) -> dict:
    return RoleOutput(role, dma_id, 0.0, 0.0, [], 'down', ['disabled'], 'down').to_dict()


def _clock(as_of) -> pd.Timestamp:
    if as_of is None:
        raise ValueError('as_of is required (scenario clock, never wall clock)')
    t = pd.Timestamp(as_of)
    return t.tz_localize('UTC') if t.tzinfo is None else t.tz_convert('UTC')


def run_roles(state: State, as_of) -> dict:
    """All role outputs keyed role -> dma_id -> RoleOutput dict, plus the reports/impact side outputs."""
    as_of = _clock(as_of)
    ids = sorted(state.master['dma_id'])
    roles = {k: {} for k in ('temporal', 'hydraulic', 'reports', 'impact')}
    extra = {'reports': None, 'impact': None}

    if 'temporal' in state.disabled:
        roles['temporal'] = {d: _down('temporal', d) for d in ids}
    else:
        roles['temporal'] = {o['dma_id']: o for o in run_temporal_role(state.metrics, ids, as_of)['role_outputs']}
    if 'hydraulic' in state.disabled:
        roles['hydraulic'] = {d: _down('hydraulic', d) for d in ids}
    else:
        r = run_hydraulic_role(state.pressure_events, state.work_orders, state.metrics, ids, state.feed, as_of)
        roles['hydraulic'] = {o['dma_id']: o for o in r['role_outputs']}
    if 'reports' in state.disabled:
        roles['reports'] = {d: _down('reports', d) for d in ids}
    else:
        rr = run_reports_role(state.reports, state.gazetteer, state.master, state.boundaries, as_of=as_of)
        roles['reports'] = {o['dma_id']: o for o in rr['role_outputs']}
        extra['reports'] = rr
    if 'impact' in state.disabled:
        roles['impact'] = {d: _down('impact', d) for d in ids}
        details = {d: impact.exposure(d, state.master, state.sites, state.boundaries, state.work_orders, roles['temporal'].get(d)
                                      if roles['temporal'][d]['status'] != 'down' else None) for d in ids}
        extra['impact'] = {'details': details}
    else:
        tmp = {d: o for d, o in roles['temporal'].items() if o['status'] != 'down'}
        ir = impact.run_impact_role(ids, state.master, state.sites, state.boundaries, state.work_orders, tmp, as_of)
        roles['impact'] = {o['dma_id']: o for o in ir['role_outputs']}
        extra['impact'] = ir
    return {'roles': roles, 'extra': extra, 'ids': ids, 'as_of': as_of}


def _patterns(dma_id, roles) -> list[dict]:
    out = []
    t = roles['temporal'].get(dma_id)
    if t and t['status'] != 'down':
        for f in t['flags']:
            if f.startswith('pattern:'):
                out.append({'type': f.split(':', 1)[1], 'evidence': t['evidence']})
    h = roles['hydraulic'].get(dma_id)
    if h and h['status'] != 'down':
        if 'open_leak_wo' in h['flags']:
            out.append({'type': 'open_leak_work_order', 'evidence': [e for e in h['evidence'] if e['field'].startswith('wo_')]})
        if any(e['field'] == 'pressure_kpa' for e in h['evidence']):
            out.append({'type': 'pressure_event', 'evidence': [e for e in h['evidence'] if e['field'].startswith('pressure')]})
        if 'repair_confirmed' in h['flags']:
            out.append({'type': 'repair_confirmed', 'evidence': [e for e in h['evidence'] if e['field'] in ('repair_closed_at', 'resolution_code')]})
    r = roles['reports'].get(dma_id)
    if r and r['status'] != 'down' and r['score'] > 0:
        out.append({'type': 'report_cluster', 'evidence': r['evidence']})
    return out


def rank_detail(state: State, as_of) -> dict:
    run = run_roles(state, as_of)
    roles, extra, ids, as_of = run['roles'], run['extra'], run['ids'], run['as_of']
    impact_down = 'impact' in state.disabled
    reports_alerts = (extra['reports'] or {}).get('alerts_bn', {})
    items = []
    for d in ids:
        rd = {k: (None if roles[k][d]['status'] == 'down' else roles[k][d]) for k in ('temporal', 'hydraulic', 'reports')}
        f = fusion.fuse(d, rd, state.feed.get(d) or _feed_from_hydraulic(rd['hydraulic']))
        ex = extra['impact']['details'][d]
        prio = impact.fallback_priority(f['belief'], ex['parts']) if impact_down else impact.priority(f['belief'], ex['parts'], f['confidence'])
        missing = list(f['roles_missing']) + (['impact'] if impact_down else [])
        caveats = list(f['caveats'])
        review = f['review_required']
        if impact_down:
            caveats.append('Impact model unavailable: fallback ranker (belief x exposure) used; manual review required')
            review = True
        h = rd['hydraulic']
        t = rd['temporal']
        fd = state.feed.get(d) or _feed_from_hydraulic(h)
        pats = _patterns(d, roles)
        factors = {'belief': f['belief'], 'plausibility': f['plausibility'], 'uncertainty': f['uncertainty'], 'conflict_K': f['conflict_K'],
                   'rules_fired': f['rules_fired'], 'confidence_label': f['confidence_label'], 'action_kind': f['action_kind'],
                   'population_est': ex['population'], 'exposure': {k: round(v, 3) for k, v in ex['parts'].items()},
                   'ranker': 'fallback' if impact_down else 'ahp', 'pressure_sensor': fd is not None}
        for fld in ('night_flow_uplift_pct', 'apparent_loss_ratio', 'night_flow_cusum_7d'):
            e = next((x for x in (t['evidence'] if t else []) if x['field'] == fld), None)
            if e:
                factors[fld] = e['value']
        for fld in ('wo_id', 'wo_age_days'):
            e = next((x for x in (h['evidence'] if h else []) if x['field'] == fld), None)
            if e:
                factors[fld] = e['value']
        rep = rd['reports']
        if rep and rep['score'] > 0:
            for fld in ('unique_reports_6h', 'raw_reports_6h', 'social_share', 'amplification_ratio'):
                e = next((x for x in rep['evidence'] if x['field'] == fld), None)
                if e:
                    factors[fld] = e['value']
            factors['reports_flags'] = rep['flags']
        if 'F1' in f['rules_fired']:
            factors['metrics_flat'] = True
        ctx_roles = {k: rd[k] for k in rd}
        item = {'rank': 0, 'dma_id': d, 'score': round(prio, 3), 'confidence': f['confidence'], 'review_required': bool(review),
                'patterns': pats,
                'role_scores': {k: (None if roles[k][d]['status'] == 'down' else roles[k][d]['score']) for k in ('temporal', 'hydraulic', 'reports', 'impact')},
                'roles_missing': missing, 'factors': factors,
                'impact': {'nrw_band_kl_day': ex['nrw_band_kl_day'], 'critical_sites_400m': ex['critical_sites']},
                'next_step': f['next_step'], 'caveats': caveats,
                # CONTRACT enum is live|stale|offline: a DMA with no pressure sensor reporting is shown as 'offline'
                'freshness': {'pressure_status': (fd or {}).get('feed_status', 'offline'), 'last_live_at': (fd or {}).get('last_live_at')},
                'rank_frozen_at': f['rank_frozen_at'], 'model_version': MODEL_VERSION, 'policy_version': fusion.POLICY_VERSION,
                'alert_bn': alert_bn(d, f, ctx_roles, reports_alerts.get(d)),
                'explanation': card(d, f, ctx_roles, ex, {p['type'] for p in pats}),
                '_mass': f['mass']}
        items.append(item)
    items.sort(key=lambda i: (-i['score'], i['dma_id']))
    for n, it in enumerate(items, 1):
        it['rank'] = n
    impact.assign_crews(items, state.crews, as_of)                          # F8
    for it in items:
        it['factors']['mass'] = it.pop('_mass')
    items = _clean(items)
    return {'queue': items, 'roles': roles, 'extra': extra, 'as_of': as_of.isoformat(),
            'audit': list(state.audit)}


def _clean(o):
    """JSON-clean: numpy scalars -> python, NaN/NaT -> None, Timestamps -> ISO strings."""
    import math
    import numpy as np
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, set)):
        return [_clean(v) for v in o]
    if isinstance(o, np.generic):
        o = o.item()
    if isinstance(o, pd.Timestamp):
        return o.isoformat()
    if o is pd.NaT:
        return None
    if isinstance(o, float) and (math.isnan(o) or math.isinf(o)):
        return None
    return o


def _feed_from_hydraulic(h):
    if not h:
        return None
    e = next((x for x in h['evidence'] if x['field'] == 'pressure_feed'), None)
    if not e or e['value'] == 'unknown':
        return None
    return {'feed_status': e['value'], 'last_live_at': e['source_ts']}


def rank(state: State, as_of) -> list[dict]:
    return rank_detail(state, as_of)['queue']
