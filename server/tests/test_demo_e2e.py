"""The judge-facing demo (docs/DEMO.md) as a regression test: Scenario B and C through the real HTTP API."""
import importlib

import pytest

pytest.importorskip('fastapi')
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope='module')
def c(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setenv('NRW_DB_PATH', str(tmp_path_factory.mktemp('db') / 'demo.db'))
    from server.api import main
    importlib.reload(main)
    yield TestClient(main.app)
    mp.undo()


@pytest.fixture(autouse=True)
def reset(c):
    c.post('/scenarios/reset')
    for t in ('temporal', 'hydraulic', 'reports', 'impact', 'model'):
        c.post(f'/admin/fail/{t}?on=false')
    yield
    c.post('/scenarios/reset')


def item(c, dma):
    return next(i for i in c.get('/queue').json() if i['dma_id'] == dma)


def test_demo_scenario_b_report_flood(c):
    before = item(c, 'DMA-DHN-003')
    assert not before['review_required']
    assert c.post('/scenarios/b/replay').status_code == 200
    d = item(c, 'DMA-DHN-003')
    assert d['review_required'] and d['confidence'] < 0.5 and d['rank'] <= 5
    assert 'verification' in d['next_step'].lower() and 'F1' in d['factors']['rules_fired']
    assert (d['factors']['unique_reports_6h'], d['factors']['raw_reports_6h']) == (6, 10) and d['factors']['social_share'] == 0.8
    assert d['alert_bn'] and d['factors']['crew_suggestion'] is None
    detail = c.get('/dma/DMA-DHN-003').json()
    assert {o['role'] for o in detail['role_outputs']} == {'temporal', 'hydraulic', 'reports', 'impact'}
    rep = c.get('/dma/DMA-DHN-003/reports').json()
    assert any(g['size'] > 1 for g in rep['dedup_groups'])


def test_demo_scenario_c_stale_pressure(c):
    assert c.post('/scenarios/c/replay').status_code == 200
    for dma, last, status in (('DMA-GUL-014', '2025-12-01T14:32:00Z', 'stale'), ('DMA-MDP-007', '2025-12-01T10:05:00Z', 'offline')):
        i = item(c, dma)
        assert i['freshness']['pressure_status'] == status and i['rank_frozen_at'] == last
        assert i['confidence'] <= 0.45 and i['review_required'] and i['factors']['crew_suggestion'] is None
    dhn = item(c, 'DMA-DHN-003')
    assert dhn['freshness']['pressure_status'] == 'live' and not dhn['review_required']
    ev = next(o for o in c.get('/dma/DMA-GUL-014').json()['role_outputs'] if o['role'] == 'temporal')['evidence']
    assert ev[0]['source_ts'].startswith('2025-12-01T00:00')        # last known reading keeps its ORIGINAL timestamp


def test_demo_resilience_switches_and_recovery(c):
    for role in ('temporal', 'reports', 'impact'):
        c.post(f'/admin/fail/{role}')
        top = c.get('/queue').json()[0]
        assert role in top['roles_missing'] and top['review_required']
        assert c.get('/health').json()['status'] == 'degraded'
        c.post(f'/admin/fail/{role}?on=false')
    assert c.get('/health').json()['status'] == 'ok'
    c.post('/admin/fail/model')
    assert c.get('/health').json()['components']['queue_source'] == 'snapshot'
    assert len(c.get('/queue').json()) == 8                           # last good snapshot still served


def test_demo_invalid_ingest_rejects_and_keeps_queue(c):
    r = c.post('/ingest/dma_metrics', content=open('Data_Pack/samples/invalid_ingest.csv', 'rb').read(), headers={'content-type': 'text/csv'}).json()
    assert r['accepted'] == 0 and len(r['rejected']) == 6
    assert len(c.get('/queue').json()) == 8
