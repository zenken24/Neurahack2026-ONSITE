import pandas as pd
from server.ingest.validate import ingest_csv, ingest_source, split_flags, api_result
from server.ingest.scenarios import apply_feed_status
from server.ingest.history import PACK, load_all_metrics

S = PACK / 'samples'
IDS = set(pd.read_csv(S / 'dma_master.csv').dma_id)


def test_invalid_ingest_rejects_all_six_with_reasons():
    r = ingest_csv('dma_metrics', S / 'invalid_ingest.csv', IDS)
    assert r['accepted'] == 0 and len(r['rejected']) == 6
    reasons = ' | '.join(x['reason'] for x in r['rejected'])
    for needle in ('below minimum', 'invalid timestamp', 'unknown dma_id', 'invalid data_quality_flags', 'non-numeric', 'missing required'):
        assert needle in reasons
    assert set(api_result(r)) == {'accepted', 'rejected'}


def test_sample_metrics_accepted_and_flags_split():
    r = ingest_csv('dma_metrics', S / 'dma_metrics.csv', IDS)
    assert r['accepted'] == 17 and not r['rejected']
    assert all(isinstance(f, list) for f in r['rows'].data_quality_flags)
    assert split_flags('stale|estimated') == ['stale', 'estimated']
    assert 'ground_truth_tag' not in r['rows'].columns        # labels kept apart, never fed to roles
    assert 'billing_batch_artifact' in set(r['labels'].ground_truth_tag.dropna())


def test_work_orders_null_assignee_is_missing_and_pressure_events_ok():
    wo = ingest_csv('work_orders', S / 'work_orders.csv', IDS)
    assert wo['accepted'] == 4 and wo['rows'].assignee_role.isna().sum() == 2
    pe = ingest_csv('pressure_events', S / 'pressure_events.csv', IDS)
    assert pe['accepted'] == 3


def test_duplicate_metric_row_rejected():
    df = pd.read_csv(S / 'dma_metrics.csv', dtype=str).head(1)
    r = ingest_source('dma_metrics', pd.concat([df, df]), IDS)
    assert r['accepted'] == 1 and r['rejected'][0]['reason'].startswith('duplicate')


def test_scenario_c_overlay_keeps_last_known_values_and_original_timestamp():
    m = load_all_metrics()['metrics']
    out, feed = apply_feed_status(m, PACK / 'scenarios/scenario_c_stale_pressure/pressure_feed_status.json')
    assert feed['DMA-GUL-014']['feed_status'] == 'stale' and feed['DMA-MDP-007']['feed_status'] == 'offline'
    last = out[(out.dma_id == 'DMA-GUL-014')].sort_values('ts').iloc[-1]
    assert last.night_flow_kl_h == 21.5 and set(last.data_quality_flags) == {'stale', 'estimated'}
    assert last.observed_ts == pd.Timestamp('2025-12-01T00:00:00Z') and last.ts == pd.Timestamp('2025-12-01T18:00:00Z')
