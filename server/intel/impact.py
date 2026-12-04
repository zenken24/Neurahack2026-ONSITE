"""Role 4 - Impact ranker.

AHP (analytic hierarchy process): five criteria, an explicit pairwise comparison matrix, weights from its
principal eigenvector, and a consistency ratio that must stay < 0.1 (tested). Ranking factors are visible.

  criterion        meaning                                           normalised to 0..1 by
  belief           fused belief in physical loss (from fusion)       as is
  excess_loss      estimated excess loss, kL/day                     / 200, capped at 1
  critical_sites   clinic/hospital/school within 400 m               1 - prod(1 - weight), hospital .9 clinic .8 school .5
  sla              work-order urgency: hours left of 168             1 - hours/168 (no open WO: 0.2)
  population       population_est                                    / 60000, capped at 1

RoleOutput('impact') carries the EXPOSURE part (every criterion except belief, weights renormalised):
"how much does it matter if this is real". The fused priority adds belief and a confidence factor.

Crew assignment is a SUGGESTION for the human coordinator (no auto-dispatch): greedy by rank, matching crew
type, shift window at as_of, status available, and max_jobs_per_shift. A DMA without a slot is
"queued - capacity" (crews exist but are full) or "queued - no crew on shift/of this type".
Fallback ranker (model service unavailable): fallback_priority() - belief x exposure, no confidence factor.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .reports import Evidence, RoleOutput, _km, _point_in_poly

ROLE_VERSION = 'impact-v1.0'
SITE_RADIUS_M = 400
SITE_W = {'hospital': 0.9, 'clinic': 0.8, 'school': 0.5}
CRITERIA = ['belief', 'excess_loss', 'critical_sites', 'sla', 'population']
LEVELS = np.array([5.0, 3.0, 2.5, 2.0, 1.0])      # relative importance judgements (Saaty 1-9 scale ratios)
LOSS_CAP_KL, POP_CAP, SLA_WINDOW_H, NO_WO_URGENCY = 200.0, 60000.0, 168.0, 0.2
RI = {1: 0, 2: 0, 3: 0.58, 4: 0.90, 5: 1.12}      # Saaty random index


def ahp_matrix() -> np.ndarray:
    """Pairwise matrix a_ij = importance_i / importance_j, clipped to the 1/9..9 scale."""
    a = np.clip(LEVELS[:, None] / LEVELS[None, :], 1 / 9, 9)
    return a


def ahp_weights(a: np.ndarray | None = None) -> tuple[dict, float]:
    a = ahp_matrix() if a is None else a
    vals, vecs = np.linalg.eig(a)
    k = int(np.argmax(vals.real))
    w = np.abs(vecs[:, k].real)
    w = w / w.sum()
    n = len(a)
    ci = (vals[k].real - n) / (n - 1)
    cr = ci / RI[n] if RI[n] else 0.0
    return dict(zip(CRITERIA, [float(x) for x in w])), float(cr)


WEIGHTS, CONSISTENCY_RATIO = ahp_weights()


def critical_sites(dma_id, master: pd.DataFrame, sites: pd.DataFrame, boundaries: dict | None) -> list[dict]:
    """Sites within 400 m of the DMA centroid, or inside / within 400 m of its polygon vertices."""
    m = master.set_index('dma_id').loc[dma_id]
    ring = None
    for f in (boundaries or {}).get('features', []):
        if f['properties'].get('dma_id') == dma_id:
            ring = f['geometry']['coordinates'][0]
    out = []
    for _, s in sites.iterrows():
        d = _km(m['centroid_lat'], m['centroid_lon'], s['lat'], s['lon']) * 1000
        if ring:
            if _point_in_poly(s['lon'], s['lat'], ring):
                d = min(d, 0.0)
            else:
                d = min([d] + [_km(lat, lon, s['lat'], s['lon']) * 1000 for lon, lat in ring])
        if d <= SITE_RADIUS_M:
            out.append({'site_id': s['site_id'], 'name': s['name'], 'site_type': s['site_type'], 'distance_m': int(round(d))})
    return sorted(out, key=lambda x: (-SITE_W.get(x['site_type'], 0.3), x['distance_m']))


def _sites_score(sites: list[dict]) -> float:
    p = 1.0
    for s in sites:
        p *= 1 - SITE_W.get(s['site_type'], 0.3)
    return 1 - p


def _sla_urgency(dma_id, work_orders: pd.DataFrame) -> tuple[float, float | None]:
    w = work_orders[(work_orders['dma_id'] == dma_id) & (work_orders['status'] != 'closed')]
    w = w.dropna(subset=['sla_hours_remaining'])
    if w.empty:
        return NO_WO_URGENCY, None
    h = float(w['sla_hours_remaining'].min())
    return 1 - min(max(h, 0.0), SLA_WINDOW_H) / SLA_WINDOW_H, h


def exposure(dma_id, master, sites, boundaries, work_orders, temporal_out: dict | None) -> dict:
    """Non-belief criteria for one DMA, with the numbers behind them."""
    cs = critical_sites(dma_id, master, sites, boundaries)
    pop = float(master.set_index('dma_id').loc[dma_id].get('population_est') or 0)
    excess = None
    if temporal_out:
        excess = next((e['value'] for e in temporal_out['evidence'] if e['field'] == 'excess_loss_kl_day_est'), None)
    sla, sla_h = _sla_urgency(dma_id, work_orders)
    parts = {'excess_loss': min(1.0, (excess or 0.0) / LOSS_CAP_KL), 'critical_sites': _sites_score(cs),
             'sla': sla, 'population': min(1.0, pop / POP_CAP)}
    band = [round(excess * 0.75), round(excess * 1.25)] if excess and excess > 0 else [0, 10]
    return {'parts': parts, 'critical_sites': cs, 'excess_kl_day': excess, 'sla_hours': sla_h,
            'population': int(pop), 'nrw_band_kl_day': band}


def exposure_score(parts: dict) -> float:
    ks = [k for k in CRITERIA if k != 'belief']
    tot = sum(WEIGHTS[k] for k in ks)
    return float(sum(WEIGHTS[k] * parts[k] for k in ks) / tot)


def run_impact_role(dma_ids, master, sites, boundaries, work_orders, temporal_by_dma: dict, as_of) -> dict:
    outs, details = [], {}
    for d in dma_ids:
        ex = exposure(d, master, sites, boundaries, work_orders, temporal_by_dma.get(d))
        details[d] = ex
        ev = [Evidence('critical_sites_400m', [f"{s['site_type']}:{s['site_id']}" for s in ex['critical_sites']]),
              Evidence('excess_loss_kl_day_est', ex['excess_kl_day']),
              Evidence('sla_hours_remaining_min', ex['sla_hours']),
              Evidence('population_est', ex['population'])]
        outs.append(RoleOutput('impact', d, round(exposure_score(ex['parts']), 3), 0.8, ev, 'ok', [], ROLE_VERSION).to_dict())
    return {'role_outputs': outs, 'details': details, 'weights': WEIGHTS, 'consistency_ratio': CONSISTENCY_RATIO,
            'as_of': pd.Timestamp(as_of).isoformat(), 'version': ROLE_VERSION}


def priority(belief: float, exp_parts: dict, confidence: float) -> float:
    """AHP score over all five criteria x confidence factor (never full weight on low-confidence beliefs)."""
    s = WEIGHTS['belief'] * belief + sum(WEIGHTS[k] * exp_parts[k] for k in CRITERIA if k != 'belief')
    return float(s * (0.6 + 0.4 * confidence))


def fallback_priority(belief: float, exp_parts: dict) -> float:
    """Fallback ranker when the impact model is down: belief x exposure, no learned or confidence terms."""
    return float(belief * (0.5 + 0.5 * exposure_score(exp_parts)))


# ----------------------------------------------------------------------------- crews
def crew_type_for(next_kind: str) -> str | None:
    return {'acoustic_survey': 'acoustic_survey', 'meter_audit': 'meter_audit',
            'pressure_survey': 'pressure_survey'}.get(next_kind)


def assign_crews(items: list[dict], crews: pd.DataFrame, as_of) -> None:
    """Annotate queue items IN PLACE: factors.queue_state / crew_suggestion. Suggestion only; a human assigns."""
    as_of = pd.Timestamp(as_of)
    on = crews[(crews['status'] == 'available') & (crews['shift_start'] <= as_of) & (crews['shift_end'] > as_of)]
    slots = {r.crew_id: int(r.max_jobs_per_shift) for r in on.itertuples()}
    for it in items:                                   # items are already sorted by rank
        f = it['factors']
        kind = f.get('action_kind')
        ctype = crew_type_for(kind) if kind else None
        if ctype is None:
            f['queue_state'], f['crew_suggestion'] = 'no_crew_action', None
            continue
        if it['review_required'] and kind != 'meter_audit':
            f['queue_state'] = 'review_first'          # a human must verify before any crew is suggested
            f['crew_suggestion'] = None
            continue
        match = [r for r in on.itertuples() if r.crew_type == ctype]
        if not match:
            exists = (crews['crew_type'] == ctype).any()
            f['queue_state'] = 'queued - no crew on shift' if exists else 'queued - no crew of this type'
            f['crew_suggestion'] = None
            continue
        free = [r for r in match if slots[r.crew_id] > 0]
        if not free:
            f['queue_state'], f['crew_suggestion'] = 'queued - capacity', None
            continue
        c = free[0]
        slots[c.crew_id] -= 1
        f['queue_state'], f['crew_suggestion'] = 'dispatchable', c.crew_id
