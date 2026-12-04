"""OFFLINE robustness evidence (like validation.py: never imported by rank()).

  1. hard_validation()   harder labelled episodes: noise, heavy tails, missing days, drift, small leaks,
                         and a leak hidden under a billing batch (a known blind spot)
  2. anchor_robustness() the generated history is anchored on each DMA's first real day: pretend that day
                         was off by +-10% and re-seed the generator; do the scenario conclusions survive?
  3. parameter_sweep()   the fusion masses and the AHP importance levels are judgement calls: shake them
                         +-20% at random; how often do the scenario conclusions survive?
Run:  python -m server.intel.robustness
"""
from __future__ import annotations

import sys

import numpy as np
import pandas as pd

from ..ingest.history import HISTORY_DAYS, SEED, _series, generate_hard_episodes, generate_history
from . import fusion, impact, ranker
from .state import load_state
from .temporal import run_temporal_role
from .validation import LEAK_T, scenario_checklist, _pats


def hard_validation(n: int = 20) -> tuple[pd.DataFrame, pd.DataFrame]:
    ep = generate_hard_episodes(n)
    ep['ts'] = pd.to_datetime(ep['ts'], utc=True)
    ep['observed_ts'] = ep['ts']
    ep['data_quality_flags'] = ep['data_quality_flags'].map(lambda s: s.split('|'))
    meta = ep.drop_duplicates('dma_id').set_index('dma_id')[['episode_kind', 'difficulty']]
    truth = ep.sort_values('ts').groupby('dma_id')['label'].last()
    res = run_temporal_role(ep.drop(columns=['label', 'episode_kind', 'difficulty']), as_of=ep['ts'].max())
    rows = []
    for o in res['role_outputs']:
        k, lv = meta.loc[o['dma_id']]
        rows.append({'difficulty': lv, 'kind': k, 'truth_loss': truth[o['dma_id']] == 'physical_loss',
                     'flagged': o['score'] >= LEAK_T, 'artifact': 'billing_artifact' in _pats(o), 'surge': 'demand_surge' in _pats(o)})
    d = pd.DataFrame(rows)
    by_kind = d.groupby(['difficulty', 'kind']).agg(n=('flagged', 'size'), flagged=('flagged', 'mean'),
                                                   named_artifact=('artifact', 'mean'), named_surge=('surge', 'mean')).round(2).reset_index()
    out = []
    for lv in ['easy', 'medium', 'hard']:
        x = d[d.difficulty == lv]
        tp = int((x.truth_loss & x.flagged).sum()); fp = int((~x.truth_loss & x.flagged).sum()); fn = int((x.truth_loss & ~x.flagged).sum())
        blind = x[x.kind == 'leak_under_billing']
        x2 = x[x.kind != 'leak_under_billing']
        tp2 = int((x2.truth_loss & x2.flagged).sum()); fn2 = int((x2.truth_loss & ~x2.flagged).sum())
        out.append({'difficulty': lv, 'episodes': len(x), 'precision': round(tp / max(tp + fp, 1), 2), 'recall': round(tp / max(tp + fn, 1), 2),
                    'recall_excluding_leak_under_billing': round(tp2 / max(tp2 + fn2, 1), 2), 'leak_under_billing_caught': round(float(blind.flagged.mean()), 2)})
    return pd.DataFrame(out), by_kind


def detection_curve(n: int = 30, noise: float = 2.0) -> pd.DataFrame:
    """Detection rate versus leak size (extra night flow as a fraction of normal night flow), medium noise.
    Also the false-alarm rate on normal days with the same noise."""
    rng = np.random.default_rng(SEED + 21)
    rows, truth = [], {}
    for frac in [0.0, 0.04, 0.08, 0.12, 0.16, 0.20, 0.30, 0.50]:
        for e in range(n):
            dma = f'DC-{int(frac * 100):03d}-{e:03d}'
            base_m = float(rng.uniform(250, 700)); base_nf = float(rng.uniform(0.35, 0.7)) * base_m / 24; ratio = float(rng.uniform(0.02, 0.06))
            start = pd.Timestamp('2025-10-04', tz='UTC')
            for ts, m, nf, inflow in _series(rng, base_m, base_nf, ratio, HISTORY_DAYS, start, noise):
                rows.append((dma, ts, m, nf, inflow, ['ok']))
            extra = frac * base_nf
            rows.append((dma, start + pd.Timedelta(days=HISTORY_DAYS), base_m, base_nf + extra, base_m / (1 - ratio) + extra * 24 * 0.9, ['ok']))
            truth[dma] = frac
    ep = pd.DataFrame(rows, columns=['dma_id', 'ts', 'metered_consumption_kl', 'night_flow_kl_h', 'inflow_kl', 'data_quality_flags'])
    ep['observed_ts'] = ep['ts']
    res = run_temporal_role(ep, as_of=ep['ts'].max())
    d = pd.DataFrame([{'leak_pct_of_night_flow': int(round(truth[o['dma_id']] * 100)), 'flagged': o['score'] >= LEAK_T} for o in res['role_outputs']])
    return d.groupby('leak_pct_of_night_flow').agg(episodes=('flagged', 'size'), flagged_pct=('flagged', lambda x: round(100 * x.mean()))).reset_index()


def _checks_pass(st) -> dict:
    return {c['scenario'] + ': ' + c['check'][:48]: c['ok'] for c in scenario_checklist(st)}


def anchor_robustness(trials: int = 12) -> pd.DataFrame:
    tally: dict[str, int] = {}
    rng = np.random.default_rng(11)
    for t in range(trials):
        st = load_state()
        orig = st.metrics[~st.metrics['generated']]
        scale = {d: float(rng.uniform(0.9, 1.1)) for d in orig['dma_id'].unique()}
        gen = generate_history(orig, seed=500 + t, anchor_scale=scale)
        gen['ts'] = pd.to_datetime(gen['ts'], utc=True)
        gen['observed_ts'] = gen['ts']
        gen['data_quality_flags'] = gen['data_quality_flags'].map(lambda s: s.split('|'))
        st.metrics = pd.concat([orig, gen], ignore_index=True).sort_values(['dma_id', 'ts']).reset_index(drop=True)
        for k, ok in _checks_pass(st).items():
            tally[k] = tally.get(k, 0) + int(ok)
    return pd.DataFrame([{'check': k, 'held': f'{v}/{trials}'} for k, v in tally.items()])


def parameter_sweep(draws: int = 60, spread: float = 0.2) -> pd.DataFrame:
    base_params, base_levels = dict(fusion.PARAMS), impact.LEVELS.copy()
    orig_run = ranker.run_roles
    cache: dict = {}

    def cached(state, as_of):                       # roles do not depend on the swept numbers: compute once
        key = (str(as_of), tuple(sorted(state.feed)), len(state.reports), len(state.metrics), tuple(state.work_orders['status']))
        if key not in cache:
            cache[key] = orig_run(state, as_of)
        return cache[key]
    ranker.run_roles = cached
    rng = np.random.default_rng(3)
    tally: dict[str, int] = {}
    try:
        for _ in range(draws):
            fusion.PARAMS = {k: float(min(0.99, v * rng.uniform(1 - spread, 1 + spread))) if 'cap' in k or k.endswith('_N') else float(v * rng.uniform(1 - spread, 1 + spread))
                             for k, v in base_params.items()}
            impact.LEVELS = base_levels * rng.uniform(1 - spread, 1 + spread, size=len(base_levels))
            impact.WEIGHTS, impact.CONSISTENCY_RATIO = impact.ahp_weights()
            for k, ok in _checks_pass(load_state()).items():
                tally[k] = tally.get(k, 0) + int(ok)
    finally:
        fusion.PARAMS = base_params
        impact.LEVELS = base_levels
        impact.WEIGHTS, impact.CONSISTENCY_RATIO = impact.ahp_weights()
        ranker.run_roles = orig_run
    return pd.DataFrame([{'check': k, 'held': f'{v}/{draws}'} for k, v in tally.items()])


def main():
    print(detection_curve().to_string(index=False))
    lv, kinds = hard_validation()
    print(lv.to_string(index=False)); print(kinds.to_string(index=False))
    print(anchor_robustness().to_string(index=False)); print(parameter_sweep().to_string(index=False))


if __name__ == '__main__':
    sys.exit(main())
