import pandas as pd
from server.ingest.history import PACK, load_all_metrics, generate_history, generate_episodes
from server.ingest.scenarios import apply_feed_status
from server.intel.temporal import run_temporal_role

S = PACK / 'scenarios'


def out(res, dma):
    return next(o for o in res['role_outputs'] if o['dma_id'] == dma)


def pats(o):
    return {f.split(':')[1] for f in o['flags'] if f.startswith('pattern:')}


def test_history_is_generated_labelled_and_leaves_originals_alone():
    m = load_all_metrics()
    gen = m['metrics'][m['metrics'].generated]
    assert gen.groupby('dma_id').size().eq(28).all() and gen.dma_id.nunique() == 8
    assert (gen.night_flow_kl_h < gen.inflow_kl / 24).all()
    orig = m['metrics'][~m['metrics'].generated]
    assert len(orig) == 17
    for d, g in gen.groupby('dma_id'):                                  # history ends before the first real day
        assert g.ts.max() < orig[orig.dma_id == d].ts.min()
    a = generate_history(orig, seed=1); b = generate_history(orig, seed=1)
    assert a.equals(b)


def test_baseline_gul014_physical_loss_with_two_patterns_on_mdp007():
    r = run_temporal_role(load_all_metrics()['metrics'], as_of='2025-12-01T18:00:00Z')
    g = out(r, 'DMA-GUL-014')
    assert g['score'] > 0.35 and 'night_flow_uplift' in pats(g) and g['confidence'] >= 0.8
    assert out(r, 'DMA-DHN-003')['score'] == 0.0 and out(r, 'DMA-UTT-011')['score'] == 0.0   # billing day / quiet DMA


def test_scenario_a_billing_artifact_is_suppressed_not_a_leak():
    m = load_all_metrics([S / 'scenario_a_billing_spike/dma_metrics_overlay.csv'])['metrics']
    j = out(run_temporal_role(m, as_of='2025-12-02T06:00:00Z'), 'DMA-JTR-002')
    assert 'billing_artifact' in pats(j) and j['score'] < 0.1


def test_scenario_c_stale_lowers_confidence_and_degrades():
    base = load_all_metrics()['metrics']
    m, _ = apply_feed_status(base, S / 'scenario_c_stale_pressure/pressure_feed_status.json')
    r = run_temporal_role(m, as_of='2025-12-01T18:00:00Z')
    for d in ('DMA-GUL-014', 'DMA-MDP-007'):
        o = out(r, d)
        assert o['status'] == 'degraded' and o['confidence'] <= 0.5
    assert out(r, 'DMA-DHN-003')['confidence'] >= 0.8                      # live feed unchanged


def test_scenario_d_multi_cause_and_e_after_closure_drops():
    d = load_all_metrics([S / 'scenario_d_combined_stress/dma_metrics_overlay.csv'])['metrics']
    o = out(run_temporal_role(d, as_of='2025-12-03T06:00:00Z'), 'DMA-MDP-007')
    assert {'night_flow_uplift', 'demand_surge'} <= pats(o)
    e = load_all_metrics([S / 'scenario_e_case_closure/dma_metrics_normalize.csv'])['metrics']
    assert out(run_temporal_role(e, as_of='2025-12-02T06:00:00Z'), 'DMA-GUL-014')['score'] == 0.0


def test_holdout_injection_offline_self_test():
    m = load_all_metrics([PACK / 'samples/holdout_injection.csv'])['metrics']
    r = run_temporal_role(m, as_of='2025-12-02T06:00:00Z')
    assert out(r, 'DMA-BRD-005')['score'] > 0.5 and out(r, 'DMA-UTT-011')['score'] == 0.0
    assert 'no_flow_data' in out(r, 'DMA-BRD-005')['flags'] and out(r, 'DMA-BRD-005')['confidence'] <= 0.6


def test_no_clock_leak_and_no_ground_truth_use():
    m = load_all_metrics()['metrics'].copy()
    m['ground_truth_tag'] = 'physical_leak_onset'                               # must be ignored
    early = run_temporal_role(m, as_of='2025-11-29T12:00:00Z')                  # future rows invisible
    assert out(early, 'DMA-GUL-014')['score'] < 0.2


def test_episode_validation_precision_recall():
    ep = generate_episodes()
    ep['ts'] = pd.to_datetime(ep.ts, utc=True)
    ep['observed_ts'] = ep.ts
    ep['data_quality_flags'] = ep.data_quality_flags.map(lambda s: s.split('|'))
    last_ts = ep.ts.max()
    tp = fp = fn = 0
    kinds = ep.drop_duplicates('dma_id').set_index('dma_id').episode_kind
    res = run_temporal_role(ep.drop(columns=['label', 'episode_kind']), as_of=last_ts)
    for o in res['role_outputs']:
        pred = o['score'] >= 0.3
        true = kinds[o['dma_id']] in ('physical_leak', 'leak_plus_heat')
        tp += pred and true; fp += pred and not true; fn += (not pred) and true
        if kinds[o['dma_id']] == 'billing_artifact':
            assert 'billing_artifact' in pats(o)
    precision, recall = tp / max(tp + fp, 1), tp / max(tp + fn, 1)
    assert precision >= 0.9 and recall >= 0.9, (precision, recall)
