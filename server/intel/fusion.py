"""Fusion = Dempster-Shafer over {loss, no_loss} + an explicit policy layer. Versioned, logged.

Frame: THETA = {L: physical loss, N: no physical loss}. A mass is (L, N, T) with T = ignorance (mass on THETA).
  1. Each role -> mass function from its score/flags (the mappings are small, explicit tables below).
  2. Reliability discounting: m' = r*m, T' = 1 - r*(L+N), with r = the role's own confidence
     (stale/estimated data, feed status and baseline depth are already inside that confidence).
  3. Dempster's rule, one role at a time. Outputs: belief = m(L), plausibility = m(L)+m(T),
     uncertainty = m(T), conflict K (accumulated: 1 - prod(1 - K_i)).
  4. Policy layer (rules F1..F8) maps belief / uncertainty / K to confidence, review_required, next step.

Lessons built in (docs/model_combination_recommendation.md):
  - a role that RAN and found nothing is vacuous (T=1); only status 'down' is a gap (roles_missing)
  - no pressure event is not evidence of no loss (hydraulic never gives N, except a confirmed repair)
  - degraded mode is a rule: stale/offline input forces confidence <= 0.45, review_required, no auto-dispatch
  - a confirmed repair is evidence (hydraulic repair_confirmed -> N)
  - degraded + plausibility > 0.8 -> "verify when the feed recovers", never just "monitor"
ground_truth_tag is never an input here.
"""
from __future__ import annotations

import json
import logging
from typing import NamedTuple

POLICY_VERSION = 'fusion-ds-v1.0'
log = logging.getLogger('intel.fusion')

CONF_CAP_DEGRADED = 0.45         # F2
CONF_CAP_F1 = 0.45               # F1: reports vs flat metrics -> never medium/high confidence
CONF_CAP_NO_SENSOR = 0.49        # F9: no pressure data for the DMA -> never medium/high
ROLE_DOWN_PENALTY = 0.15         # F6
AGREE_BOOST = 0.10               # F4
CONF_HIGH, CONF_REVIEW = 0.70, 0.50
REPORTS_HIGH, FLAT_TEMPORAL, FLAT_HYDRAULIC = 0.30, 0.10, 0.20     # F1 thresholds


# Every judgement-call number in one place (sensitivity-tested in server/intel/robustness.py)
PARAMS = {
    'temporal_L_gain': 1.6, 'temporal_L_cap': 0.95, 'artifact_N': 0.8, 'clean_N': 0.75, 'surge_N': 0.5,
    'hydraulic_L_gain': 1.4, 'hydraulic_L_cap': 0.9, 'repair_N': 0.6,
    'reports_L_gain': 1.2, 'reports_L_cap': 0.8,
}


class Mass(NamedTuple):
    L: float
    N: float
    T: float

    @property
    def belief(self): return self.L
    @property
    def plausibility(self): return self.L + self.T


VACUOUS = Mass(0.0, 0.0, 1.0)


def _norm(L, N):
    s = L + N
    if s > 1:
        L, N = L / s, N / s
    return Mass(L, N, max(0.0, 1 - L - N))


def discount(m: Mass, r: float) -> Mass:
    r = min(max(r, 0.0), 1.0)
    return Mass(m.L * r, m.N * r, 1 - r * (m.L + m.N))


def combine(a: Mass, b: Mass) -> tuple[Mass, float]:
    """Dempster's rule on the 2-element frame. Returns (combined mass, conflict K of this step)."""
    K = a.L * b.N + a.N * b.L
    if K >= 0.999:
        return VACUOUS, 1.0                      # total conflict: say nothing, flag it
    d = 1 - K
    L = (a.L * b.L + a.L * b.T + a.T * b.L) / d
    N = (a.N * b.N + a.N * b.T + a.T * b.N) / d
    return Mass(L, N, max(0.0, 1 - L - N)), K


# ----------------------------------------------------------------------------- role -> mass
def _pats(out):
    return {f.split(':', 1)[1] for f in out['flags'] if f.startswith('pattern:')}


def temporal_mass(out: dict) -> Mass:
    if 'no_data' in out['flags'] or 'thin_baseline' in out['flags']:
        return VACUOUS
    pats = _pats(out)
    L = min(PARAMS['temporal_L_cap'], PARAMS['temporal_L_gain'] * out['score'])
    if 'billing_artifact' in pats and 'night_flow_uplift' not in pats:
        N = PARAMS['artifact_N']                  # billing artefact: strong evidence of "not a physical loss"
    elif not pats:
        N = PARAMS['clean_N'] * (1 - out['score'])  # ran on a clean 28-day baseline, nothing unusual
    elif pats == {'demand_surge'}:
        N = PARAMS['surge_N']                     # explained by demand
    else:
        N = 0.0
    return _norm(L, N)


def hydraulic_mass(out: dict) -> Mass:
    if 'repair_confirmed' in out['flags'] and 'open_leak_wo' not in out['flags']:
        return Mass(0.0, PARAMS['repair_N'], 1 - PARAMS['repair_N'])   # a confirmed repair is evidence of N
    L = min(PARAMS['hydraulic_L_cap'], PARAMS['hydraulic_L_gain'] * out['score'])              # absence of events is NOT evidence of N
    return _norm(L, 0.0)


def reports_mass(out: dict) -> Mass:
    if out['score'] <= 0:
        return VACUOUS                            # "no reports" is not "role down"
    return _norm(min(PARAMS['reports_L_cap'], PARAMS['reports_L_gain'] * out['score']), 0.0)


MASS_FN = {'temporal': temporal_mass, 'hydraulic': hydraulic_mass, 'reports': reports_mass}


# ----------------------------------------------------------------------------- fusion + policy
def fuse(dma_id: str, roles: dict, feed: dict | None) -> dict:
    """roles: {'temporal'|'hydraulic'|'reports': RoleOutput dict or None when down}. feed: {feed_status, last_live_at} or None."""
    rules, caveats = [], []
    present = {k: v for k, v in roles.items() if v is not None and v['status'] != 'down'}
    missing = [k for k in ('temporal', 'hydraulic', 'reports') if k not in present]

    t, h, r = (present.get(k) for k in ('temporal', 'hydraulic', 'reports'))
    # F1: reports spike while SCADA/metrics stay flat -> verification-first, hydraulic confidence halved
    f1 = bool(r and t and r['score'] >= REPORTS_HIGH and t['score'] < FLAT_TEMPORAL
              and (h is None or h['score'] < FLAT_HYDRAULIC))
    if f1:
        rules.append('F1')

    masses, detail = [], {}
    for k, o in present.items():
        m = MASS_FN[k](o)
        rel = o['confidence'] * (0.5 if (f1 and k == 'hydraulic') else 1.0)
        md = discount(m, rel)
        masses.append(md)
        detail[k] = {'raw': [round(x, 3) for x in m], 'reliability': round(rel, 3), 'discounted': [round(x, 3) for x in md]}
    fused, notK = VACUOUS, 1.0
    for md in masses:
        fused, K = combine(fused, md)
        notK *= (1 - K)
    K_total = 1 - notK
    bel, pl, unc = fused.L, fused.L + fused.T, fused.T

    # confidence: how decisive the evidence is, reduced by conflict
    conf = max(fused.L, fused.N) * (1 - K_total)
    pats = set()
    for o in (t,):
        if o:
            pats = _pats(o)
    agree = bool(t and h and r and min(t['score'], h['score'], r['score']) >= 0.3)
    if agree:                                                     # F4
        conf = min(0.95, conf + AGREE_BOOST); rules.append('F4')
    if missing:                                                   # F6
        conf = max(0.0, conf - ROLE_DOWN_PENALTY); rules.append('F6')
        caveats.append('Role(s) unavailable: ' + ', '.join(missing) + '; fused from the remaining roles')

    stale_feed = bool(feed and feed['feed_status'] in ('stale', 'offline'))
    stale_data = bool(t and 'stale_or_estimated_data' in t['flags'])
    degraded = stale_feed or stale_data or bool(t and t['status'] == 'degraded' and 'stale_observation' in t['flags'])
    frozen = None
    if degraded:                                                  # F2
        rules.append('F2')
        conf = min(conf, CONF_CAP_DEGRADED)
        if feed and stale_feed:
            frozen = feed.get('last_live_at')
            caveats.append(f"Pressure feed {feed['feed_status']} since {feed.get('last_live_at')}; last known readings shown with their original timestamps")
        if stale_data:
            caveats.append('Latest metrics are stale/estimated; confidence capped')
    if feed is None and h is not None:                            # F9: missing pressure data
        rules.append('F9')
        conf = min(conf, CONF_CAP_NO_SENSOR)
        caveats.append('No pressure sensor reporting for this DMA: hydraulic evidence is missing, confidence capped')
    if 'billing_artifact' in pats and 'night_flow_uplift' in pats:
        caveats.append('A billing batch is present, but night flow also rose (billing does not move night flow): a physical loss is still suspected')
    elif 'billing_artifact' in pats:                              # F3 (suppression itself happens in temporal)
        rules.append('F3')
        caveats.append('Consumption jump looks like a billing batch (metered up, inflow flat): suspected metering artifact, not physical loss')
    if {'demand_surge', 'night_flow_uplift'} <= pats:             # F5
        rules.append('F5')
        caveats.append('Multiple causes: demand surge together with a suspected physical-loss pattern')
    if f1:
        conf = min(conf, CONF_CAP_F1)
        caveats.append('Reports spike while DMA metrics stay flat: verification-first, hydraulic confidence lowered')

    review = conf < CONF_REVIEW or degraded or f1 or bool(missing)     # F7: low confidence -> human review (PDF section 10)
    if conf < CONF_REVIEW:
        rules.append('F7')
    label = 'high' if conf >= CONF_HIGH else 'medium' if conf >= CONF_REVIEW else 'low'
    if degraded:
        label = 'low'                                             # never high on stale/missing data

    # next safe step (suspected loss / needs verification wording; a human decides)
    if 'billing_artifact' in pats and bel < 0.25:
        step, kind = 'Meter / billing data review (suspected data artifact, not physical loss)', 'meter_audit'
    elif f1:
        step, kind = 'Needs verification: call back reporters / site visit before any crew dispatch', 'acoustic_survey'
    elif degraded and (bel >= 0.5 or pl > 0.8):
        step, kind = 'Needs verification when the pressure feed recovers (or manual check); acoustic survey only with human approval', 'acoustic_survey'
    elif bel >= 0.5:
        step, kind = 'Acoustic survey to verify before excavation (suspected loss; human approval required)', 'acoustic_survey'
    elif bel >= 0.25:
        step, kind = 'Needs verification: field check before any dispatch', 'acoustic_survey'
    else:
        step, kind = 'Monitor', None

    out = {'dma_id': dma_id, 'belief': round(bel, 3), 'plausibility': round(pl, 3), 'uncertainty': round(unc, 3),
           'conflict_K': round(K_total, 3), 'confidence': round(float(min(max(conf, 0.0), 1.0)), 3),
           'confidence_label': label, 'review_required': bool(review), 'rules_fired': sorted(set(rules)),
           'caveats': caveats, 'next_step': step, 'action_kind': kind, 'roles_missing': missing,
           'rank_frozen_at': frozen, 'degraded': bool(degraded), 'multi_cause': 'F5' in rules,
           'mass': detail, 'policy_version': POLICY_VERSION}
    log.info(json.dumps({'event': 'fusion', 'dma_id': dma_id, 'rules_fired': out['rules_fired'],
                         'inputs': {k: v['score'] for k, v in present.items()},
                         'output': {k: out[k] for k in ('belief', 'plausibility', 'conflict_K', 'confidence', 'review_required')},
                         'policy_version': POLICY_VERSION}))
    return out
