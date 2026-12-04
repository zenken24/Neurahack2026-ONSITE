"""Explanation: templates filled ONLY from stored evidence fields (no LLM, nothing invented).
English priority card + Bangla alert. Wording: suspected loss / needs verification / unusual pattern."""
from __future__ import annotations

from .text_norm import to_bn_digits

CONF_BN = {'high': 'উচ্চ', 'medium': 'মাঝারি', 'low': 'কম'}


def _ev(out, field):
    if not out:
        return None
    return next((e for e in out['evidence'] if e['field'] == field), None)


def _fmt(e):
    if e is None:
        return None
    b = '' if e.get('baseline') is None else f" (baseline {e['baseline']})"
    return f"{e['field']} = {e['value']}{b}"


def evidence_lines(roles: dict) -> list[str]:
    want = {'temporal': ['night_flow_kl_h', 'night_flow_uplift_pct', 'apparent_loss_ratio', 'excess_loss_kl_day_est'],
            'hydraulic': ['pressure_kpa', 'wo_id', 'wo_age_days', 'pressure_feed'],
            'reports': ['unique_reports_6h', 'raw_reports_6h', 'social_share']}
    lines = []
    for role, fields in want.items():
        for f in fields:
            s = _fmt(_ev(roles.get(role), f))
            if s:
                lines.append(f'{role}: {s}')
    return lines


def card(dma_id, fused, roles, ex, patterns) -> dict:
    sites = ', '.join(f"{s['name']} ({s['site_type']}, {s['distance_m']} m)" for s in ex['critical_sites']) or 'none within 400 m'
    pat = ', '.join(sorted(patterns)) or 'no unusual pattern'
    alt = []
    if 'billing_artifact' in patterns:
        alt.append('billing / metering artefact rather than physical loss')
    if 'demand_surge' in patterns:
        alt.append('demand surge (e.g. heat) rather than a leak')
    if fused['rules_fired'] and 'F1' in fused['rules_fired']:
        alt.append('amplified or repeated reports rather than a real supply problem')
    if fused['degraded']:
        alt.append('stale or missing data hiding the real state')
    return {
        'pattern': f'Suspected loss: {pat}' if fused['belief'] >= 0.25 else f'Unusual pattern: {pat}',
        'evidence': evidence_lines(roles),
        'impact': f"Estimated excess loss band {ex['nrw_band_kl_day']} kL/day; population ~{ex['population']}; critical sites: {sites}",
        'next_step': fused['next_step'],
        'caveat': fused['caveats'],
        'alternatives_considered': alt or ['none identified from the available data'],
        'human_must_decide': 'Whether to dispatch a crew; the platform never dispatches automatically.',
        'belief': fused['belief'], 'plausibility': fused['plausibility'], 'conflict_K': fused['conflict_K'],
    }


def alert_bn(dma_id, fused, roles, reports_alert: str | None) -> str:
    """Bangla alert: the reports sentence when there is one, plus a sentence from the computed metrics, plus confidence."""
    parts = []
    if reports_alert:
        parts.append(reports_alert)
    up = _ev(roles.get('temporal'), 'night_flow_uplift_pct')
    pats = {f.split(':', 1)[1] for f in (roles.get('temporal') or {'flags': []})['flags'] if f.startswith('pattern:')}
    if 'billing_artifact' in pats and 'night_flow_uplift' not in pats:
        parts.append(f'{dma_id}: বিলিং ব্যাচের কারণে ব্যবহার বেশি দেখাচ্ছে; সম্ভবত তথ্যগত সমস্যা, পানি ক্ষতি নয়। মিটার/বিলিং যাচাই প্রয়োজন।')
    elif up and up['value'] and up['value'] > 0 and 'night_flow_uplift' in pats:
        parts.append(f"{dma_id}: রাতের প্রবাহ স্বাভাবিকের চেয়ে {to_bn_digits(round(up['value']))}% বেশি; সন্দেহজনক পানি ক্ষতি, যাচাই প্রয়োজন।")
    if fused['degraded']:
        parts.append('চাপের তথ্য পুরনো বা অনুপস্থিত; সর্বশেষ পরিচিত মান দেখানো হচ্ছে।')
    if not parts:
        return ''
    parts.append(f"আত্মবিশ্বাস: {CONF_BN[fused['confidence_label']]}।" + (' মানব পর্যালোচনা প্রয়োজন।' if fused['review_required'] else ''))
    return ' '.join(parts)
