"""Platform API tests (B: T7-T13) against A's real intel.rank(). Run: python -m pytest server/tests -q"""
import pytest

pytest.importorskip('fastapi')
from fastapi.testclient import TestClient  # noqa: E402

INVALID = 'Data_Pack/samples/invalid_ingest.csv'


@pytest.fixture(scope='module')
def client(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setenv('NRW_DB_PATH', str(tmp_path_factory.mktemp('db') / 'test.db'))
    import importlib
    from server.api import main
    importlib.reload(main)
    yield TestClient(main.app)
    mp.undo()


@pytest.fixture(autouse=True)
def clean(client):
    client.post('/scenarios/reset')
    for t in ('temporal', 'hydraulic', 'reports', 'impact', 'model', 'db'):
        client.post(f'/admin/fail/{t}?on=false')
    yield


def _item(client, dma):
    return next(i for i in client.get('/queue').json() if i['dma_id'] == dma)


# ---------------------------------------------------------------- T7 / T10: real rank()
def test_queue_is_real_rank_and_matches_contract(client):
    r = client.get('/queue')
    assert r.status_code == 200 and r.headers['X-Queue-Source'] == 'intel'
    q = r.json()
    assert [i['rank'] for i in q] == list(range(1, len(q) + 1))
    assert {'DMA-GUL-014', 'DMA-DHN-003', 'DMA-MDP-007'} <= {i['dma_id'] for i in q}
    for i in q:
        assert set(i['role_scores']) == {'temporal', 'hydraulic', 'reports', 'impact'}
        assert i['model_version'] and i['policy_version'] and i['factors']
    assert r.headers['X-Model-Version'] and r.headers['X-As-Of'].startswith('2025-')


def test_no_high_confidence_on_stale_or_missing(client):
    client.post('/scenarios/c/replay')
    for i in client.get('/queue').json():
        if i['freshness']['pressure_status'] != 'live' or i['roles_missing']:
            assert i['confidence'] < 0.5 and i['review_required'], i['dma_id']


def test_dma_detail_uses_real_role_outputs(client):
    d = client.get('/dma/DMA-GUL-014').json()
    assert {o['role'] for o in d['role_outputs']} == {'temporal', 'hydraulic', 'reports', 'impact'}
    assert all('placeholder' not in o['flags'] for o in d['role_outputs'])
    assert d['timeline']['metrics'] and all('ground_truth_tag' not in m for m in d['timeline']['metrics'])
    assert any(m['generated'] for m in d['timeline']['metrics'])          # extended history is labelled
    assert client.get('/dma/DMA-XXX-999').status_code == 404


# ---------------------------------------------------------------- scenarios
def test_replay_b_report_flood_verification_first(client):
    r = client.post('/scenarios/b/replay').json()
    assert r['as_of'].startswith('2025-12-01T17:18')
    i = _item(client, 'DMA-DHN-003')
    assert i['review_required'] and i['confidence'] < 0.5
    assert 'F1' in i['factors']['rules_fired']
    rep = client.get('/dma/DMA-DHN-003/reports').json()
    assert len(rep['reports']) >= 10 and any(g['size'] > 1 for g in rep['dedup_groups'])


def test_replay_c_stale_pressure_degrades(client):
    client.post('/scenarios/c/replay')
    gul, mdp, dhn = (_item(client, d) for d in ('DMA-GUL-014', 'DMA-MDP-007', 'DMA-DHN-003'))
    assert gul['freshness'] == {'pressure_status': 'stale', 'last_live_at': '2025-12-01T14:32:00Z'}
    assert mdp['freshness']['pressure_status'] == 'offline'
    assert gul['confidence'] < 0.5 and mdp['confidence'] < 0.5 and gul['rank_frozen_at']
    assert dhn['freshness']['pressure_status'] == 'live'
    h = client.get('/health').json()
    assert {'DMA-GUL-014', 'DMA-MDP-007'} <= set(h['components']['pressure_feeds_not_live'])
    assert 'DMA-DHN-003' not in h['components']['pressure_feeds_not_live']


def test_replay_e_closes_case_in_audit_and_keeps_owner(client):
    cid = client.post('/cases', json={'dma_id': 'DMA-GUL-014', 'owner': 'coordinator.e'}).json()['case_id']
    r = client.post('/scenarios/e/replay').json()
    assert cid in r['cases_updated']
    c = next(c for c in client.get('/cases').json() if c['case_id'] == cid)
    assert c['status'] == 'closed' and c['owner'] == 'coordinator.e'
    last = c['audit'][-1]
    assert last['action'] == 'work_order_merge' and 'WO-8831' in last['note'] and 'leak_repaired' in last['note']


# ---------------------------------------------------------------- ingest
def test_invalid_ingest_rejected_and_reported(client):
    with open(INVALID, 'rb') as f:
        r = client.post('/ingest/dma_metrics', content=f.read(), headers={'content-type': 'text/csv'})
    body = r.json()
    assert r.status_code == 200 and body['accepted'] == 0 and len(body['rejected']) == 6
    assert all({'row', 'reason'} <= set(x) for x in body['rejected'])
    assert client.post('/ingest/nope', content=b'a\n1').status_code == 404


def test_ingest_json_rows(client):
    rows = [{'dma_id': 'DMA-GUL-014', 'ts': '2025-12-02T00:00:00Z', 'metered_consumption_kl': '707',
             'night_flow_kl_h': '21.9', 'inflow_kl': '781', 'data_quality_flags': 'ok'},
            {'dma_id': 'DMA-NOPE-1', 'ts': 'yesterday', 'metered_consumption_kl': 'x', 'night_flow_kl_h': '1',
             'data_quality_flags': 'ok'}]
    body = client.post('/ingest/dma_metrics', json=rows).json()
    assert body['accepted'] == 1 and len(body['rejected']) == 1


# ---------------------------------------------------------------- T9 cases
def test_case_flow_with_audit(client):
    c = client.post('/cases', json={'dma_id': 'DMA-GUL-014', 'owner': 'coordinator.rahim'}).json()
    assert c['status'] == 'open' and c['owner'] == 'coordinator.rahim' and c['next_step']
    cid = c['case_id']
    assert client.post(f'/cases/{cid}/transition', json={'to': 'assigned', 'actor': 'x'}).status_code == 409
    assert client.post(f'/cases/{cid}/transition', json={'to': 'closed', 'actor': 'x'}).status_code == 409
    steps = [('assigned', {'assigned_to': 'CREW-N1'}), ('acknowledged', {}), ('in_progress', {}),
             ('resolved', {'note': 'joint leak found, call 01711234567'}), ('closed', {})]
    for to, extra in steps:
        r = client.post(f'/cases/{cid}/transition', json={'to': to, 'actor': 'coordinator.rahim', **extra})
        assert r.status_code == 200, r.text
    c = r.json()
    assert c['status'] == 'closed' and c['owner'] == 'coordinator.rahim' and c['assigned_to'] == 'CREW-N1'
    audit = client.get(f'/cases/{cid}/audit').json()
    assert [a['to'] for a in audit] == ['open', 'assigned', 'acknowledged', 'in_progress', 'resolved', 'closed']
    assert '01711234567' not in str(audit) and '[phone]' in audit[4]['note']
    assert cid in client.get('/cases/export.csv').text


def test_escalate_and_validation(client):
    cid = client.post('/cases', json={'dma_id': 'DMA-MDP-007', 'owner': 'analyst'}).json()['case_id']
    assert client.post(f'/cases/{cid}/transition', json={'to': 'escalated', 'actor': 'analyst'}).status_code == 200
    assert client.post('/cases', json={'dma_id': 'bad', 'owner': 'a'}).status_code == 422
    assert client.post(f'/cases/{cid}/transition', json={'to': 'assigned', 'actor': ''}).status_code == 422


# ---------------------------------------------------------------- T12 resilience + observability
def test_one_role_down_fuses_rest_and_surfaces_gap(client):
    client.post('/admin/fail/temporal')
    q = client.get('/queue').json()
    assert all('temporal' in i['roles_missing'] and i['role_scores']['temporal'] is None for i in q)
    h = client.get('/health').json()
    assert h['status'] == 'degraded' and h['components']['roles']['temporal'] == 'down'


def test_model_down_serves_last_good_snapshot_with_review(client):
    before = {i['dma_id']: i['rank'] for i in client.get('/queue').json()}
    client.post('/admin/fail/model')
    r = client.get('/queue')
    assert r.headers['X-Queue-Source'] == 'snapshot'
    q = r.json()
    assert {i['dma_id']: i['rank'] for i in q} == before                 # last good ranking, not mock data
    assert all(i['review_required'] and 'Model service unavailable' in i['caveats'][0] for i in q)
    client.post('/admin/fail/model?on=false')
    assert client.get('/queue').headers['X-Queue-Source'] == 'intel'


def test_db_down_is_read_only(client):
    cid = client.post('/cases', json={'dma_id': 'DMA-DHN-003', 'owner': 'coord'}).json()['case_id']
    client.post('/admin/fail/db')
    assert any(c['case_id'] == cid for c in client.get('/cases').json())  # cached read
    assert client.post('/cases', json={'dma_id': 'DMA-DHN-003', 'owner': 'coord'}).status_code == 503
    assert client.post(f'/cases/{cid}/transition', json={'to': 'escalated', 'actor': 'c'}).status_code == 503
    assert client.get('/health').json()['components']['db'] == 'down'
    client.post('/admin/fail/db?on=false')
    assert client.post(f'/cases/{cid}/transition', json={'to': 'escalated', 'actor': 'c'}).status_code == 200


def test_health_and_metrics(client):
    h = client.get('/health').json()
    assert h['status'] == 'ok' and h['components']['db'] == 'ok' and h['components']['queue_source'] == 'intel'
    client.get('/queue')
    m = client.get('/metrics').text
    for name in ('nrw_http_requests_total', 'nrw_rank_duration_seconds', 'nrw_queue_items', 'nrw_role_up',
                 'nrw_fusion_rules_fired_total', 'nrw_db_up'):
        assert name in m
    assert 'route="/queue"' in m


def test_map(client):
    m = client.get('/map').json()
    assert len(m['dmas']) == 8 and all(d['rank'] for d in m['dmas'])
    assert m['boundaries']['features'] and m['sites']
