"""Role 1 - Temporal / NRW anomaly.

Per DMA, against ITS OWN baseline (28 clean days, robust median + MAD):
  - night-flow uplift % and robust z-score, CUSUM drift over the last 7 days
  - apparent loss = inflow - metered (and ratio to inflow) with robust z-score
  - signature classifier -> patterns:
        night_flow_uplift, apparent_loss_widening  (physical-loss evidence)
        billing_artifact   (metered up, inflow flat, apparent loss negative / billing_batch flag)
        demand_surge       (metered and inflow up together, night flow flat)
  - billing_artifact suppresses the score (x0.2); it is not a leak.
Uses `as_of` (scenario clock) only. ground_truth_tag is dropped on entry and never read.
Stale/estimated/interpolated latest data, a stale clock, or a thin baseline LOWER confidence.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .reports import Evidence, RoleOutput

ROLE_VERSION = 'temporal-v1.0'
BASE_DAYS = 28
MIN_BASE_DAYS = 7
BAD_FLAGS = {'stale', 'estimated', 'interpolated'}
STALE_AFTER_H = 72            # daily data: two missed readings tolerated; older than this vs as_of -> degraded
NF_UPLIFT_MIN = 0.10          # +10% night flow before it counts as a pattern
NF_Z_MIN = 3.0
SURGE_MIN = 0.08              # billing-artefact rule: metered up at least this much
SURGE_REL = 0.04              # demand surge: metered AND inflow each at least +4% ...
SURGE_Z = 3.0                 # ... AND at least 3 robust spreads above THIS DMA's own baseline
MAD_FLOOR = 0.02              # MAD never below 2% of the median (short, smooth baselines)
CUSUM_K, CUSUM_H = 0.5, 4.0


def _robust(x: pd.Series):
    med = float(np.median(x))
    mad = float(np.median(np.abs(x - med))) * 1.4826
    return med, max(mad, abs(med) * MAD_FLOOR, 1e-9)


def _cusum(z: np.ndarray) -> float:
    s = 0.0
    for v in z:
        s = max(0.0, s + v - CUSUM_K)
    return s


def _iso(t):
    return None if t is None or pd.isna(t) else pd.Timestamp(t).isoformat()


def _squash(x: float, half: float) -> float:
    """0 at x<=0, 0.5 at x=half, ->1 as x grows."""
    return float(max(0.0, x) / (max(0.0, x) + half))


def score_dma(dma_id: str, g: pd.DataFrame, as_of: pd.Timestamp) -> RoleOutput:
    g = g[g['ts'] <= as_of].sort_values('ts')
    if g.empty:
        return RoleOutput('temporal', dma_id, 0.0, 0.2, [Evidence('observations', 0)], 'degraded',
                          ['no_data'], ROLE_VERSION)
    last = g.iloc[-1]
    flags_last = set(last['data_quality_flags'])
    day = last['ts'].normalize()
    # baseline: one row per earlier day, clean rows only, no billing_batch rows
    prior = g[(g['ts'] < day) & ~g['data_quality_flags'].map(lambda f: bool(set(f) & (BAD_FLAGS | {'billing_batch'})))]
    prior = prior.assign(_d=prior['ts'].dt.normalize()).drop_duplicates('_d', keep='last').tail(BASE_DAYS)
    n_base = len(prior)
    flags, evidence, patterns = [], [], []
    age_h = (as_of - last['observed_ts']).total_seconds() / 3600
    src = _iso(last['observed_ts'])

    nf = float(last['night_flow_kl_h'])
    has_flow = pd.notna(last['inflow_kl']) and pd.notna(last['metered_consumption_kl'])
    if n_base < 3:
        return RoleOutput('temporal', dma_id, 0.0, 0.2,
                          [Evidence('baseline_days', n_base, None, src)], 'degraded', ['thin_baseline'], ROLE_VERSION)

    nf_med, nf_sd = _robust(prior['night_flow_kl_h'])
    nf_up = (nf - nf_med) / nf_med
    nf_z = (nf - nf_med) / nf_sd
    recent = g[g['ts'].dt.normalize() <= day].assign(_d=lambda d: d['ts'].dt.normalize()).drop_duplicates('_d', keep='last').tail(7)
    cus = _cusum(((recent['night_flow_kl_h'] - nf_med) / nf_sd).to_numpy())
    evidence += [Evidence('night_flow_kl_h', round(nf, 2), round(nf_med, 2), src),
                 Evidence('night_flow_uplift_pct', round(nf_up * 100, 1), 0.0, src),
                 Evidence('night_flow_z', round(nf_z, 2), 0.0, src),
                 Evidence('night_flow_cusum_7d', round(cus, 2), CUSUM_H, src)]

    physical = 0.0
    if nf_up >= NF_UPLIFT_MIN and nf_z >= NF_Z_MIN:
        patterns.append('night_flow_uplift')
        physical = 0.65 * _squash(nf_up, 0.35) + 0.35 * _squash(nf_z / 10, 0.5)
    if cus >= CUSUM_H and 'night_flow_uplift' in patterns:
        flags.append('sustained_drift')

    al_z = al_ratio = None
    if has_flow:
        m, inflow = float(last['metered_consumption_kl']), float(last['inflow_kl'])
        pr = prior.dropna(subset=['inflow_kl', 'metered_consumption_kl'])
        al, al_ratio = inflow - m, (inflow - m) / inflow
        if len(pr) >= 3:
            ratio_hist = (pr['inflow_kl'] - pr['metered_consumption_kl']) / pr['inflow_kl']
            r_med = float(np.median(ratio_hist))
            r_sd = max(float(np.median(np.abs(ratio_hist - r_med))) * 1.4826, 0.005)
            al_z = (al_ratio - r_med) / r_sd
            m_med, m_sd = _robust(pr['metered_consumption_kl'])
            i_med, i_sd = _robust(pr['inflow_kl'])
            m_up, i_up = m / m_med - 1, inflow / i_med - 1
            surge = m_up >= SURGE_REL and i_up >= SURGE_REL and (m - m_med) / m_sd >= SURGE_Z and (inflow - i_med) / i_sd >= SURGE_Z
            evidence += [Evidence('apparent_loss_kl', round(al, 1), round(float(np.median(pr['inflow_kl'] - pr['metered_consumption_kl'])), 1), src),
                         Evidence('apparent_loss_ratio', round(al_ratio, 3), round(r_med, 3), src),
                         Evidence('apparent_loss_z', round(al_z, 2), 0.0, src),
                         Evidence('metered_change_pct', round(m_up * 100, 1), 0.0, src),
                         Evidence('inflow_change_pct', round(i_up * 100, 1), 0.0, src)]
            batch = 'billing_batch' in flags_last
            if batch or (m_up >= SURGE_MIN and abs(i_up) < 0.03 and al < 0):
                patterns.append('billing_artifact')
            elif surge and nf_up < NF_UPLIFT_MIN:
                patterns.append('demand_surge')
            elif surge and 'night_flow_uplift' in patterns:
                patterns.append('demand_surge')      # multi-cause (Scenario D): heat + leak together
            if al_z >= 3 and al_ratio > r_med + 0.03 and 'billing_artifact' not in patterns and 'demand_surge' not in patterns:
                patterns.append('apparent_loss_widening')
                physical = max(physical, 0.5 * _squash(al_z / 10, 0.5))
            # excess loss estimate (kL/day) from night-flow excess, labelled an estimate
            if 'night_flow_uplift' in patterns:
                evidence.append(Evidence('excess_loss_kl_day_est', round((nf - nf_med) * 24, 1), 0.0, src))
    else:
        flags.append('no_flow_data')
        if 'night_flow_uplift' in patterns:
            evidence.append(Evidence('excess_loss_kl_day_est', round((nf - nf_med) * 24, 1), 0.0, src))

    if 'billing_artifact' in patterns:
        if 'night_flow_uplift' in patterns:
            flags.append('billing_artifact_with_night_flow_uplift')   # billing never moves night flow: keep that evidence
        else:
            physical *= 0.2
            flags.append('billing_artifact_suppressed')
    score = float(min(1.0, physical))

    # confidence: baseline depth, then data-quality caps (never high on stale/missing data)
    conf = 0.85 if n_base >= 21 else 0.7 if n_base >= 14 else 0.5
    if not has_flow:
        conf = min(conf, 0.6)
    status = 'ok'
    bad = flags_last & BAD_FLAGS
    if bad:
        conf, status = min(conf, 0.45), 'degraded'
        flags.append('stale_or_estimated_data')
    if age_h > STALE_AFTER_H:
        conf, status = min(conf, 0.4), 'degraded'
        flags.append('stale_observation')
    if n_base < MIN_BASE_DAYS:
        conf = min(conf, 0.5); flags.append('short_baseline')
    evidence.append(Evidence('baseline_days', n_base, None, src))
    evidence.append(Evidence('observation_age_h', round(age_h, 1), STALE_AFTER_H, src))
    for p in patterns:
        flags.append(f'pattern:{p}')
    return RoleOutput('temporal', dma_id, round(score, 3), round(float(conf), 3), evidence, status, flags, ROLE_VERSION)


def run_temporal_role(metrics: pd.DataFrame, dma_ids: list | None = None, as_of=None) -> dict:
    """metrics: validated frame (server.ingest.validate / history.load_all_metrics).
    Returns {role_outputs, patterns, as_of, version}; role_outputs are RoleOutput dicts, one per DMA."""
    m = metrics.drop(columns=[c for c in ('ground_truth_tag', 'label') if c in metrics], errors='ignore')
    as_of_ts = pd.Timestamp(as_of, tz='UTC') if as_of is not None and pd.Timestamp(as_of).tzinfo is None else \
        (pd.Timestamp(as_of) if as_of is not None else m['ts'].max())
    outs, pats = [], {}
    for d in (dma_ids or sorted(m['dma_id'].unique())):
        o = score_dma(d, m[m['dma_id'] == d], as_of_ts)
        outs.append(o.to_dict())
        pats[d] = [f.split(':', 1)[1] for f in o.flags if f.startswith('pattern:')]
    return {'role_outputs': outs, 'patterns': pats, 'as_of': as_of_ts.isoformat(), 'version': ROLE_VERSION}
