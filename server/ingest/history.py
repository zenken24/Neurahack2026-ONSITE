"""T2 - Labelled history generator (PDF section 12: extend the history, mark generated rows).

Writes (never touches Data_Pack originals):
  data/dma_metrics_generated.csv   28 days of NORMAL history before each DMA's first observed day,
                                   generated=true. Anchored on the DMA's first observed day, with
                                   weekly seasonality and noise. All rows are 'ok' (clean baseline).
  data/validation_episodes.csv     synthetic labelled episodes (normal / leak / billing_artifact /
                                   demand_surge / leak+heat) used ONLY to measure the temporal role.
Seeded: the same seed gives byte-identical files.
Run:  python -m server.ingest.history
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

from .validate import ingest_csv

ROOT = Path(__file__).resolve().parents[2]
PACK = ROOT / 'Data_Pack'
OUT = ROOT / 'data'
HISTORY_DAYS = 28
SEED = 2026
DOW = np.array([0.00, 0.01, 0.01, 0.00, -0.01, -0.02, -0.01])     # weekly shape of demand (fraction)


def _series(rng, base_metered, base_nf, base_loss_ratio, days, start_ts, noise=1.0, heavy=False, drift=0.0, drop=0.0):
    """Normal daily rows: metered with weekly shape + noise; inflow = metered + steady apparent loss;
    night flow steady with small noise. Night flow stays below inflow/24.
    Defaults reproduce the shipped history exactly. `noise` scales every noise term, `heavy` draws
    heavy-tailed (Student t, 3 dof) noise, `drift` is a slow multiplicative trend per day, `drop` the
    fraction of days with no reading (used only by the harder validation episodes)."""
    def z():
        return rng.standard_t(3) / 1.732 if heavy else rng.normal(0, 1)
    rows = []
    for k in range(days):
        ts = start_ts + pd.Timedelta(days=k)
        trend = 1 + drift * k
        m = base_metered * trend * (1 + DOW[ts.dayofweek] + 0.006 * noise * z())
        loss = base_loss_ratio * (1 + 0.06 * noise * z())
        inflow = m / (1 - loss)
        nf = base_nf * trend * (1 + 0.012 * noise * z())
        nf = min(nf, inflow / 24 * 0.95)
        if drop and rng.random() < drop:
            continue
        rows.append((ts, round(m, 1), round(nf, 2), round(inflow, 1)))
    return rows


def generate_history(metrics: pd.DataFrame, days: int = HISTORY_DAYS, seed: int = SEED, anchor_scale: dict | None = None) -> pd.DataFrame:
    """metrics = accepted ORIGINAL rows. One generated block per DMA, ending the day before its first row."""
    rng = np.random.default_rng(seed)
    out = []
    for dma, g in metrics[~metrics['generated']].sort_values('ts').groupby('dma_id'):
        first = g.iloc[0].copy()
        k = (anchor_scale or {}).get(dma, 1.0)           # robustness test: pretend the anchor day was off by k
        first['metered_consumption_kl'] *= k
        first['night_flow_kl_h'] *= k
        first['inflow_kl'] *= k
        loss_ratio = float((first.inflow_kl - first.metered_consumption_kl) / first.inflow_kl)
        loss_ratio = min(max(loss_ratio, 0.01), 0.15)
        start = first.ts.normalize() - pd.Timedelta(days=days)
        for ts, m, nf, inflow in _series(rng, first.metered_consumption_kl, first.night_flow_kl_h, loss_ratio, days, start):
            out.append({'dma_id': dma, 'ts': ts, 'metered_consumption_kl': m, 'night_flow_kl_h': nf,
                        'inflow_kl': inflow, 'data_quality_flags': 'ok', 'generated': True})
    return pd.DataFrame(out)


def generate_episodes(n_per_kind: int = 12, seed: int = SEED) -> pd.DataFrame:
    """Synthetic labelled episodes: 28 normal days then ONE test day. Used offline only."""
    rng = np.random.default_rng(seed + 1)
    rows, kinds = [], ['normal', 'physical_leak', 'billing_artifact', 'demand_surge', 'leak_plus_heat']
    for kind in kinds:
        for e in range(n_per_kind):
            dma = f'EP-{kind[:4].upper()}-{e:03d}'
            base_m = float(rng.uniform(250, 700))
            base_nf = float(rng.uniform(0.35, 0.7)) * base_m / 24      # stays below inflow/24 (README)
            ratio = float(rng.uniform(0.02, 0.06))
            start = pd.Timestamp('2025-10-04', tz='UTC')
            for ts, m, nf, inflow in _series(rng, base_m, base_nf, ratio, HISTORY_DAYS, start):
                rows.append((dma, ts, m, nf, inflow, 'ok', 'normal', kind))
            ts = start + pd.Timedelta(days=HISTORY_DAYS)
            m, nf, inflow = base_m, base_nf, base_m / (1 - ratio)
            flags, tag = 'ok', 'normal'
            if kind == 'physical_leak':
                extra = rng.uniform(0.35, 0.9) * base_nf              # +35..90% night flow
                nf += extra; inflow += extra * 24 * 0.9; tag = 'physical_loss'
            elif kind == 'billing_artifact':
                m *= rng.uniform(1.25, 1.5); flags = 'billing_batch'; tag = 'billing_artifact'
            elif kind == 'demand_surge':
                f = rng.uniform(1.10, 1.18); m *= f; inflow *= f; tag = 'demand_surge'
            elif kind == 'leak_plus_heat':
                f = rng.uniform(1.08, 1.15); extra = rng.uniform(0.35, 0.8) * base_nf
                m *= f; nf += extra; inflow = inflow * f + extra * 24 * 0.9; tag = 'physical_loss'
            rows.append((dma, ts, round(m, 1), round(nf, 2), round(inflow, 1), flags, tag, kind))
    return pd.DataFrame(rows, columns=['dma_id', 'ts', 'metered_consumption_kl', 'night_flow_kl_h', 'inflow_kl',
                                       'data_quality_flags', 'label', 'episode_kind'])


HARD_LEVELS = {   # difficulty -> (noise x, heavy tails, leak size as fraction of night flow, missing-day share, drift/day)
    'easy': (1.0, False, (0.35, 0.9), 0.0, 0.0),
    'medium': (2.0, False, (0.20, 0.50), 0.05, 0.0),
    'hard': (4.0, True, (0.05, 0.20), 0.25, 0.003),
}
HARD_KINDS = ['normal', 'physical_leak', 'billing_artifact', 'demand_surge', 'leak_plus_heat', 'leak_under_billing']


def generate_hard_episodes(n: int = 20, seed: int = SEED) -> pd.DataFrame:
    """Harder labelled episodes for OFFLINE validation: more noise, heavy tails, missing days, slow drift,
    small leaks, and a leak hidden under a billing batch (a known blind spot). Label = physical_loss or not."""
    rng = np.random.default_rng(seed + 7)
    rows = []
    for level, (noise, heavy, leak, drop, drift) in HARD_LEVELS.items():
        for kind in HARD_KINDS:
            for e in range(n):
                dma = f'HD-{level[:3].upper()}-{kind.upper()}-{e:03d}'
                base_m = float(rng.uniform(250, 700)); base_nf = float(rng.uniform(0.35, 0.7)) * base_m / 24
                ratio = float(rng.uniform(0.02, 0.06)); start = pd.Timestamp('2025-10-04', tz='UTC')
                for ts, m, nf, inflow in _series(rng, base_m, base_nf, ratio, HISTORY_DAYS, start, noise, heavy, drift, drop):
                    rows.append((dma, ts, m, nf, inflow, 'ok', 'normal', kind, level))
                ts = start + pd.Timedelta(days=HISTORY_DAYS)
                trend = 1 + drift * HISTORY_DAYS
                m, nf, inflow = base_m * trend, base_nf * trend, base_m * trend / (1 - ratio)
                flags, tag = 'ok', 'normal'
                extra = rng.uniform(*leak) * base_nf
                if kind == 'physical_leak':
                    nf += extra; inflow += extra * 24 * 0.9; tag = 'physical_loss'
                elif kind == 'billing_artifact':
                    m *= rng.uniform(1.25, 1.5); flags = 'billing_batch'; tag = 'billing_artifact'
                elif kind == 'demand_surge':
                    f = rng.uniform(1.10, 1.18); m *= f; inflow *= f; tag = 'demand_surge'
                elif kind == 'leak_plus_heat':
                    f = rng.uniform(1.08, 1.15); m *= f; nf += extra; inflow = inflow * f + extra * 24 * 0.9; tag = 'physical_loss'
                elif kind == 'leak_under_billing':
                    m *= rng.uniform(1.25, 1.5); nf += extra; inflow += extra * 24 * 0.9; flags = 'billing_batch'; tag = 'physical_loss'
                rows.append((dma, ts, round(m, 1), round(nf, 2), round(inflow, 1), flags, tag, kind, level))
    return pd.DataFrame(rows, columns=['dma_id', 'ts', 'metered_consumption_kl', 'night_flow_kl_h', 'inflow_kl',
                                       'data_quality_flags', 'label', 'episode_kind', 'difficulty'])


def main(argv=None):
    OUT.mkdir(exist_ok=True)
    res = ingest_csv('dma_metrics', PACK / 'samples' / 'dma_metrics.csv')
    gen = generate_history(res['rows'])
    gen.to_csv(OUT / 'dma_metrics_generated.csv', index=False, date_format='%Y-%m-%dT%H:%M:%SZ')
    ep = generate_episodes()
    ep.to_csv(OUT / 'validation_episodes.csv', index=False, date_format='%Y-%m-%dT%H:%M:%SZ')
    print(f'wrote {len(gen)} generated rows ({gen.dma_id.nunique()} DMAs) and {len(ep)} episode rows to {OUT}')


if __name__ == '__main__':
    sys.exit(main())


def load_all_metrics(extra: list | None = None) -> dict:
    """Original rows (validated) + generated history. Returns {metrics, labels, rejected}.
    `labels` holds ground_truth_tag and is for offline validation only."""
    res = ingest_csv('dma_metrics', PACK / 'samples' / 'dma_metrics.csv')
    frames, labels, rejected = [res['rows']], [res['labels']], list(res['rejected'])
    gen_path = OUT / 'dma_metrics_generated.csv'
    if gen_path.exists():
        g = pd.read_csv(gen_path)
        g['ts'] = pd.to_datetime(g['ts'], utc=True)
        g['observed_ts'] = g['ts']
        g['data_quality_flags'] = g['data_quality_flags'].map(lambda s: str(s).split('|'))
        g['generated'] = True
        frames.append(g)
    for path in extra or []:
        r = ingest_csv('dma_metrics', path, partial=True)
        frames.append(r['rows']); labels.append(r['labels']); rejected += r['rejected']
    for f in frames:
        for c in ('metered_consumption_kl', 'night_flow_kl_h', 'inflow_kl'):
            f[c] = pd.to_numeric(f[c], errors='coerce').astype('float64')
    m = pd.concat(frames, ignore_index=True).sort_values(['dma_id', 'ts']).reset_index(drop=True)
    return {'metrics': m, 'labels': pd.concat(labels, ignore_index=True), 'rejected': rejected}
