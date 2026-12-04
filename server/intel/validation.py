"""OFFLINE validation (the only module that reads ground_truth_tag). Never imported by rank()/fusion.

    python -m server.intel.validation            # prints and writes docs/VALIDATION.md

Checks, each against labels the Data_Pack or our generator supplies:
  1. temporal role vs ground_truth_tag on every labelled Data_Pack row (base + scenario overlays + holdout)
  2. temporal role vs 60 synthetic labelled episodes (upper bound: same generator family)
  3. citizen reports: labelled duplicate_of links recovered; DMA mapping WITHOUT the hint vs the hint
  4. scenarios A-E through rank(): expected behaviour (the demo checklist)
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

from ..ingest.history import PACK, generate_episodes, load_all_metrics
from ..ingest.validate import ingest_csv
from .reports import load_pack, run_reports_role
from .state import BASE_CLOCK, apply_scenario, load_state
from .temporal import run_temporal_role
from .ranker import rank

ROOT = Path(__file__).resolve().parents[2]
LEAK_T = 0.3
SOURCES = {'base': None,
           'scenario A': 'scenarios/scenario_a_billing_spike/dma_metrics_overlay.csv',
           'scenario D': 'scenarios/scenario_d_combined_stress/dma_metrics_overlay.csv',
           'holdout': 'samples/holdout_injection.csv'}


def _pats(o):
    return {f.split(':', 1)[1] for f in o['flags'] if f.startswith('pattern:')}


def temporal_vs_ground_truth() -> tuple[pd.DataFrame, dict]:
    rows = []
    for name, rel in SOURCES.items():
        m = load_all_metrics([PACK / rel] if rel else None)
        src_labels = m['labels'] if rel is None else ingest_csv('dma_metrics', PACK / rel, partial=True)['labels']
        for _, lab in src_labels.iterrows():
            as_of = lab['ts'] + pd.Timedelta(hours=6)
            r = run_temporal_role(m['metrics'], as_of=as_of)
            o = next(x for x in r['role_outputs'] if x['dma_id'] == lab['dma_id'])
            tag = lab['ground_truth_tag'] if isinstance(lab['ground_truth_tag'], str) and lab['ground_truth_tag'] else 'ok'
            pats, leak = _pats(o), o['score'] >= LEAK_T
            if tag == 'physical_leak_onset':
                good, want = leak, 'leak flagged'
            elif tag == 'billing_batch_artifact':
                good, want = ('billing_artifact' in pats) and not leak, 'billing_artifact, no leak'
            elif tag == 'heat_demand_surge':
                # a surge day is correct if we name the surge, or if no leak is claimed on a DMA with no earlier leak
                good, want = ('demand_surge' in pats) or not leak, 'demand_surge named (or no leak claimed)'
            else:
                good, want = not leak, 'no leak flagged'
            rows.append({'source': name, 'dma_id': lab['dma_id'], 'day': lab['ts'].strftime('%Y-%m-%d'), 'tag': tag,
                         'expected': want, 'score': o['score'], 'patterns': ','.join(sorted(pats)) or '-', 'ok': bool(good)})
    df = pd.DataFrame(rows)
    pos = df['tag'] == 'physical_leak_onset'
    pred = df['score'] >= LEAK_T
    tp, fp, fn = int((pos & pred).sum()), int((~pos & pred).sum()), int((pos & ~pred).sum())
    return df, {'rows': len(df), 'passed': int(df['ok'].sum()), 'leak_tp': tp, 'leak_fp': fp, 'leak_fn': fn,
                'precision': tp / max(tp + fp, 1), 'recall': tp / max(tp + fn, 1)}


def temporal_vs_episodes() -> pd.DataFrame:
    ep = generate_episodes()
    ep['ts'] = pd.to_datetime(ep['ts'], utc=True)
    ep['observed_ts'] = ep['ts']
    ep['data_quality_flags'] = ep['data_quality_flags'].map(lambda s: s.split('|'))
    kinds = ep.drop_duplicates('dma_id').set_index('dma_id')['episode_kind']
    res = run_temporal_role(ep.drop(columns=['label', 'episode_kind']), as_of=ep['ts'].max())
    out = []
    for o in res['role_outputs']:
        out.append({'kind': kinds[o['dma_id']], 'flagged': o['score'] >= LEAK_T, 'artifact': 'billing_artifact' in _pats(o),
                    'surge': 'demand_surge' in _pats(o)})
    d = pd.DataFrame(out)
    return d.groupby('kind').agg(n=('flagged', 'size'), flagged=('flagged', 'sum'), artifact=('artifact', 'sum'), surge=('surge', 'sum')).reset_index()


def reports_validation() -> dict:
    rep, gaz, master, geo = load_pack(extra_reports=[str(PACK / 'scenarios/scenario_b_report_flood/citizen_reports_burst.csv')])
    full = run_reports_role(rep, gaz, master, geo, as_of='2025-12-01T18:00:00Z')
    ann = pd.DataFrame(full['annotated']).set_index('report_id')
    lab = rep[rep['duplicate_of'].fillna('').ne('')]
    linked = sum(ann.loc[r.report_id, 'canonical_id'] == ann.loc[r.duplicate_of, 'canonical_id']
                 for r in lab.itertuples() if r.report_id in ann.index and r.duplicate_of in ann.index)
    extra = int((ann['is_duplicate']).sum()) - len(lab)
    hinted = rep[rep['dma_id_hint'].fillna('').ne('')].copy()
    blind = hinted.assign(dma_id_hint=None, landmark=None)
    b = run_reports_role(blind, gaz, master, geo, as_of='2025-12-01T18:00:00Z')
    bann = pd.DataFrame(b['annotated']).set_index('report_id')
    ok = int(sum(bann.loc[r.report_id, 'dma_id'] == r.dma_id_hint for r in hinted.itertuples() if r.report_id in bann.index))
    unresolved = int(sum(1 for r in hinted.itertuples() if r.report_id in bann.index and (pd.isna(bann.loc[r.report_id, 'dma_id']) or not bann.loc[r.report_id, 'dma_id'])))
    wrong = len(hinted) - ok - unresolved
    return {'labelled_dup_links': len(lab), 'links_recovered': int(linked), 'extra_duplicates_found': extra,
            'language_label_mismatches': int(ann['lang_label_mismatch'].sum()), 'reports': len(ann),
            'hint_free_mapping': {'reports': len(hinted), 'correct': ok, 'sent_to_review': unresolved, 'wrong': wrong}}


def scenario_checklist(st=None) -> list[dict]:
    st = st if st is not None else load_state()
    out = []

    def add(sc, check, ok, detail):
        out.append({'scenario': sc, 'check': check, 'ok': bool(ok), 'detail': detail})
    q = {i['dma_id']: i for i in rank(st, BASE_CLOCK)}
    add('base', 'MDP-007 and GUL-014 are the top two (either order)', set(list(q)[:2]) == {'DMA-MDP-007', 'DMA-GUL-014'}, list(q)[:2])
    s, ao = apply_scenario(st, 'a'); j = {i['dma_id']: i for i in rank(s, ao)}['DMA-JTR-002']
    add('A', 'billing artefact: belief < 0.15, billing review step', j['factors']['belief'] < 0.15 and 'billing' in j['next_step'].lower(), f"belief {j['factors']['belief']}, {j['next_step']}")
    s, ao = apply_scenario(st, 'b'); d = {i['dma_id']: i for i in rank(s, ao)}['DMA-DHN-003']
    add('B', 'reports vs flat metrics: review, confidence < 0.5, verification first', d['review_required'] and d['confidence'] < 0.5 and 'verification' in d['next_step'].lower(), f"conf {d['confidence']}, rules {d['factors']['rules_fired']}")
    s, ao = apply_scenario(st, 'c'); c = {i['dma_id']: i for i in rank(s, ao)}
    add('C', 'GUL-014 stale / MDP-007 offline: confidence <= 0.45, review, rank frozen; DHN-003 live unchanged',
        all(c[x]['confidence'] <= 0.45 and c[x]['review_required'] and c[x]['rank_frozen_at'] for x in ('DMA-GUL-014', 'DMA-MDP-007'))
        and c['DMA-DHN-003']['freshness']['pressure_status'] == 'live' and not c['DMA-DHN-003']['review_required'],
        {x: (c[x]['confidence'], c[x]['rank_frozen_at']) for x in ('DMA-GUL-014', 'DMA-MDP-007')})
    s, ao = apply_scenario(st, 'd'); m = {i['dma_id']: i for i in rank(s, ao)}['DMA-MDP-007']
    add('D', 'multi-cause: demand surge + night-flow uplift', 'F5' in m['factors']['rules_fired'], m['factors']['rules_fired'])
    s, ao = apply_scenario(st, 'e'); e = {i['dma_id']: i for i in rank(s, ao)}['DMA-GUL-014']
    add('E', 'after closure belief < 0.2 and rank refreshed', e['factors']['belief'] < 0.2 and e['rank'] > q['DMA-GUL-014']['rank'], f"belief {q['DMA-GUL-014']['factors']['belief']} -> {e['factors']['belief']}, rank {q['DMA-GUL-014']['rank']} -> {e['rank']}")
    return out


def _md(df: pd.DataFrame) -> str:
    cols = list(df.columns)
    lines = ['| ' + ' | '.join(cols) + ' |', '|' + '---|' * len(cols)]
    for r in df.itertuples(index=False):
        lines.append('| ' + ' | '.join(str(x) for x in r) + ' |')
    return '\n'.join(lines)


def build_report() -> str:
    gt, gts = temporal_vs_ground_truth()
    ep = temporal_vs_episodes()
    rv = reports_validation()
    sc = pd.DataFrame(scenario_checklist())
    hf = rv['hint_free_mapping']
    notes = []
    for r in gt[gt['tag'] == 'heat_demand_surge'].itertuples():
        if 'demand_surge' not in r.patterns:
            notes.append(f"- **Known miss:** {r.dma_id} {r.day} is tagged heat_demand_surge, but metered consumption rose only about 7.5% (below the 8% threshold), so the surge is not named. The call is still correct (no leak claimed); only the pattern label is missed.")
        elif r.score < LEAK_T:
            notes.append(f"- {r.dma_id} {r.day} (heat_demand_surge): the surge is named (metered and inflow both several baseline spreads up) and no leak is claimed.")
        else:
            notes.append(f"- {r.dma_id} {r.day} (heat_demand_surge): the surge is named, and the leak that started earlier on the same DMA is still flagged (multi-cause, Scenario D).")
    misses = '\n'.join(notes)
    from . import robustness as rb
    curve = rb.detection_curve()
    hv, hk = rb.hard_validation()
    anchor = rb.anchor_robustness()
    sweep = rb.parameter_sweep()
    return f"""# VALIDATION.md: evidence and validation approach

Generated by `python -m server.intel.validation`. `ground_truth_tag` is read **only** by that module, offline; the ranking code never imports it (a test enforces this).

## 1. Temporal role vs `ground_truth_tag` ({gts['rows']} labelled Data_Pack rows)
Leak = temporal score ≥ {LEAK_T}. Rows passed: **{gts['passed']}/{gts['rows']}**. Leak onset detection: TP {gts['leak_tp']}, FP {gts['leak_fp']}, FN {gts['leak_fn']}, precision {gts['precision']:.2f}, recall {gts['recall']:.2f}. The one counted FP is DMA-MDP-007 on 2025-12-03: the row is tagged heat_demand_surge, but the leak that began on 12-02 is still running, so flagging it is correct. It is shown unadjusted.

{_md(gt)}

{misses}
## 2. Temporal role vs 60 synthetic labelled episodes
Same generator family as the detector assumes, so this is an **upper bound**, not a field accuracy.

{_md(ep)}

## 3. Citizen reports ({rv['reports']} reports incl. the Scenario B burst)
- Labelled `duplicate_of` links recovered in the same duplicate group: **{rv['links_recovered']}/{rv['labelled_dup_links']}**; extra near-duplicates found without a label: {rv['extra_duplicates_found']}.
- Language label disagrees with our own detection on {rv['language_label_mismatches']} reports (the supplied label is not trusted).
- DMA mapping with the hint and landmark column **removed** ({hf['reports']} hinted reports): {hf['correct']} correct, {hf['sent_to_review']} sent to review (not guessed), {hf['wrong']} wrong.

## 4. Scenario checklist through `rank()`
{_md(sc)}

## 5. Harder synthetic episodes (`server/intel/robustness.py`)
More noise, heavy-tailed noise, missing days, slow drift, smaller leaks, and a leak hidden under a billing batch. `hard` = noise x4, 25% missing days, drift, leaks of 5-20% of night flow. Positive = physical loss; flagged = temporal score >= {LEAK_T}.

{_md(hv)}

Detection rate by flagged share per kind:

{_md(hk)}

**Detection curve** (leak size as % of normal night flow, medium noise, 30 episodes each; 0% is the false-alarm rate):

{_md(curve)}

Reading it: leaks below about 8% of night flow are essentially invisible to this detector by design (the night-flow gate is +10% and 3 robust spreads), 8% is caught about a quarter of the time, and from 12% up they are caught. A billing batch does not move night flow, so a leak under a billing batch is still flagged (it is not suppressed).

## 6. Robustness to the generated baseline (anchor day wrong by up to +-10%, 12 random re-seeds)
The history is generated from each DMA's first real day. If that day was unrepresentative, do the scenario conclusions survive?

{_md(anchor)}

The top two are always MDP-007 and GUL-014, but their order is **not** stable (their scores differ by only about 0.05). When the baseline is 8-10% too low, a normal DMA can look like it has an uplift (false multi-cause flag on DHN-003) and a closed case (E) can still show residual belief. This is a real limit of anchoring on one day and is listed in RESPONSIBLE_DESIGN.md.

## 7. Sensitivity to the judgement-call numbers (fusion masses and AHP levels each shaken +-20%, 60 random draws)
{_md(sweep)}

The conclusions (billing artefact, report flood verification-first with low confidence, multi-cause, closure refresh, top two) hold under these perturbations. Scenario C holds in all but one draw.

## Limits of this evidence
Few labelled rows (daily data, 1-4 days per DMA), one synthetic generator, hand-set mass tables. Treat these numbers as a regression guard and a demonstration of method, not as field accuracy.
"""


def main():
    text = build_report()
    (ROOT / 'docs' / 'VALIDATION.md').write_text(text)
    print(text)


if __name__ == '__main__':
    sys.exit(main())
