"""Role 2 - Hydraulic / stress (hybrid score, NOT a hydraulic model: we only have pressure EVENTS,
no time series and no pipe topology).

score = 0.40 * pressure_event + 0.40 * work_order + 0.20 * demand_vs_inflow
  pressure_event : severity x recency x (duration, kPa drop below the 150 kPa nominal) - strongest open event
  work_order     : open work orders by type (suspected_leak 1.0 ... meter_audit 0.1), age (14 d = full) and SLA urgency
  demand_vs_inflow : inflow rising faster than metered consumption (up to 15 points) is unexplained by demand
Weights are set by hand (documented in docs/DATA_NOTE.md); they are not learned.

Feed reliability (applied to CONFIDENCE, the score stays raw so fusion can discount once):
  live 1.0 | stale 0.4 | offline 0.1 | no sensor -> confidence 0.3 (vacuous, never "no leak")
No pressure event is NOT evidence of no leak (prototype lesson 2): this role never argues for "no loss",
except a confirmed repair (closed leak work order, repair_confirmed flag).
Uses `as_of`; never reads ground_truth_tag.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .reports import Evidence, RoleOutput

ROLE_VERSION = 'hydraulic-v1.0'
NOMINAL_KPA = 150.0
SEV = {'low': 0.3, 'medium': 0.6, 'high': 0.9}
WO_TYPE_W = {'suspected_leak': 1.0, 'pressure_survey': 0.5, 'meter_audit': 0.1, 'illegal_connection_review': 0.1}
RELIABILITY = {'live': 1.0, 'stale': 0.4, 'offline': 0.1}
W_EVENT, W_WO, W_DEM = 0.40, 0.40, 0.20
BASE_CONF = 0.75
NO_SENSOR_CONF = 0.3
BAD = {'stale', 'estimated', 'interpolated', 'billing_batch'}


def _iso(t):
    return None if t is None or pd.isna(t) else pd.Timestamp(t).isoformat()


def _event_score(e, as_of):
    end = e['ts_end'] if pd.notna(e['ts_end']) else as_of
    end = min(end, as_of)
    dur_h = max(0.0, (end - e['ts_start']).total_seconds() / 3600)
    since_end_h = max(0.0, (as_of - end).total_seconds() / 3600)
    drop = max(0.0, NOMINAL_KPA - float(e['pressure_kpa'])) / NOMINAL_KPA
    shape = 0.6 + 0.2 * min(1.0, dur_h / 6) + 0.2 * min(1.0, drop / 0.3)
    return SEV[e['severity']] * shape * math.exp(-since_end_h / 24), dur_h, drop


def _wo_score(w, as_of):
    age_d = (as_of - w['opened_at']).total_seconds() / 86400
    sla = w['sla_hours_remaining']
    urgency = 0.2 if pd.isna(sla) else 1 - min(max(float(sla), 0.0), 168.0) / 168.0
    return WO_TYPE_W.get(w['type'], 0.1) * (0.6 * min(1.0, age_d / 14) + 0.4 * urgency), age_d


def _demand_gap(metrics: pd.DataFrame, dma_id, as_of):
    g = metrics[(metrics['dma_id'] == dma_id) & (metrics['ts'] <= as_of)].sort_values('ts')
    if g.empty:
        return 0.0, None
    last = g.iloc[-1]
    day = last['ts'].normalize()
    prior = g[(g['ts'] < day) & ~g['data_quality_flags'].map(lambda f: bool(set(f) & BAD))].dropna(subset=['inflow_kl', 'metered_consumption_kl']).tail(14)
    if len(prior) < 3 or pd.isna(last['inflow_kl']) or pd.isna(last['metered_consumption_kl']):
        return 0.0, None
    i_up = last['inflow_kl'] / prior['inflow_kl'].median() - 1
    m_up = last['metered_consumption_kl'] / prior['metered_consumption_kl'].median() - 1
    gap = i_up - m_up
    return float(min(1.0, max(0.0, gap) / 0.15)), round(float(gap) * 100, 1)


def score_dma(dma_id, events, wos, feed, metrics, as_of) -> RoleOutput:
    src = _iso(as_of)
    ev = events[events['dma_id'] == dma_id]
    ev = ev[ev['ts_start'] <= as_of]
    w = wos[wos['dma_id'] == dma_id]
    w = w[w['opened_at'] <= as_of]
    flags, evidence = [], []

    closed = w[(w['status'] == 'closed') & w['closed_at'].notna() & (w['closed_at'] <= as_of)]
    closed_leak = closed[closed['type'] == 'suspected_leak']
    if len(closed_leak):
        closed_at = closed_leak['closed_at'].max()
        ev = ev[ev['ts_start'] > closed_at]            # events that began before the repair are resolved
        flags.append('repair_confirmed')
        evidence.append(Evidence('repair_closed_at', _iso(closed_at), None, _iso(closed_at)))
        evidence.append(Evidence('resolution_code', closed_leak.sort_values('closed_at').iloc[-1].get('resolution_code'), None, _iso(closed_at)))
    open_wo = w[w['status'] != 'closed']

    best_ev, ev_row = 0.0, None
    for _, e in ev.iterrows():
        s, dur_h, drop = _event_score(e, as_of)
        if s > best_ev:
            best_ev, ev_row = s, (e, dur_h, drop)
    if ev_row is not None:
        e, dur_h, drop = ev_row
        evidence += [Evidence('pressure_kpa', float(e['pressure_kpa']), NOMINAL_KPA, _iso(e['ts_start'])),
                     Evidence('pressure_event_severity', e['severity'], None, _iso(e['ts_start'])),
                     Evidence('pressure_event_duration_h', round(dur_h, 1), None, _iso(e['ts_start']))]
    best_wo, wo_row = 0.0, None
    for _, o in open_wo.iterrows():
        s, age = _wo_score(o, as_of)
        if s > best_wo:
            best_wo, wo_row = s, (o, age)
    if wo_row is not None:
        o, age = wo_row
        evidence += [Evidence('wo_id', o['wo_id'], None, _iso(o['opened_at'])),
                     Evidence('wo_age_days', round(age, 1), 14, _iso(o['opened_at'])),
                     Evidence('wo_sla_hours_remaining', None if pd.isna(o['sla_hours_remaining']) else float(o['sla_hours_remaining']), None, _iso(o['opened_at']))]
        if o['type'] == 'suspected_leak':
            flags.append('open_leak_wo')
    dem, gap_pct = _demand_gap(metrics, dma_id, as_of)
    if gap_pct is not None:
        evidence.append(Evidence('inflow_minus_metered_change_pct', gap_pct, 0.0, src))

    score = W_EVENT * best_ev + W_WO * best_wo + W_DEM * dem

    # feed reliability
    f = feed.get(dma_id)
    if f is None and len(events[events['dma_id'] == dma_id]):
        last_e = events[events['dma_id'] == dma_id].iloc[-1]
        f = {'feed_status': last_e['feed_status'] if pd.notna(last_e['feed_status']) else 'live',
             'last_live_at': _iso(last_e['ts_end'] if pd.notna(last_e['ts_end']) else last_e['ts_start'])}
    status, conf = 'ok', BASE_CONF
    if f is None:
        conf, status = NO_SENSOR_CONF, 'degraded'
        flags.append('no_pressure_sensor')
        evidence.append(Evidence('pressure_feed', 'unknown', None, None))
    else:
        fs = f['feed_status']
        rel = RELIABILITY[fs]
        conf = BASE_CONF * rel
        evidence.append(Evidence('pressure_feed', fs, 'live', f.get('last_live_at')))
        evidence.append(Evidence('feed_reliability', rel, 1.0, f.get('last_live_at')))
        if fs != 'live':
            status = 'degraded'
            flags.append(f'feed_{fs}')
    if 'repair_confirmed' in flags:
        flags = [x for x in flags if x != 'open_leak_wo']
    return RoleOutput('hydraulic', dma_id, round(float(min(1.0, score)), 3), round(float(conf), 3), evidence, status, flags, ROLE_VERSION)


def run_hydraulic_role(pressure_events, work_orders, metrics, dma_ids, feed=None, as_of=None) -> dict:
    if as_of is None:
        raise ValueError('as_of is required (scenario clock, never wall clock)')
    as_of = pd.Timestamp(as_of)
    if as_of.tzinfo is None:
        as_of = as_of.tz_localize('UTC')
    outs = [score_dma(d, pressure_events, work_orders, feed or {}, metrics, as_of).to_dict() for d in dma_ids]
    return {'role_outputs': outs, 'as_of': as_of.isoformat(), 'version': ROLE_VERSION}
