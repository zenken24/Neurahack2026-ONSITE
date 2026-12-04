"""Tests for the platform API (T7 + T9). Run: python -m pytest server/tests -q"""
import pytest

pytest.importorskip('fastapi')
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope='module')
def client(tmp_path_factory, monkeypatch_module):
    monkeypatch_module.setenv('NRW_DB_PATH', str(tmp_path_factory.mktemp('db') / 'test.db'))
    from server.api import main
    import importlib
    importlib.reload(main)
    return TestClient(main.app)


@pytest.fixture(scope='module')
def monkeypatch_module():
    mp = pytest.MonkeyPatch()
    yield mp
    mp.undo()


def test_queue_matches_contract(client):
    r = client.get('/queue')
    assert r.status_code == 200
    q = r.json()
    assert [i['rank'] for i in q] == sorted(i['rank'] for i in q)
    assert {'DMA-GUL-014', 'DMA-DHN-003', 'DMA-MDP-007'} <= {i['dma_id'] for i in q}
    for i in q:
        assert set(i['role_scores']) == {'temporal', 'hydraulic', 'reports', 'impact'}
        assert i['model_version'] and i['policy_version']
    assert r.headers['X-Model-Version'] and r.headers['X-As-Of'].startswith('2025-')


def test_no_high_confidence_on_stale_or_missing(client):
    for i in client.get('/queue').json():
        if i['freshness']['pressure_status'] != 'live' or i['roles_missing']:
            assert i['confidence'] < 0.5 and i['review_required']


def test_dma_detail_and_reports(client):
    d = client.get('/dma/DMA-DHN-003').json()
    assert d['queue_item']['review_required'] is True
    rep = next(o for o in d['role_outputs'] if o['role'] == 'reports')
    assert 'verification_first' in rep['flags']
    assert all('ground_truth_tag' not in m for m in d['timeline']['metrics'])
    r = client.get('/dma/DMA-DHN-003/reports').json()
    assert any(g['size'] > 1 for g in r['dedup_groups'])        # Scenario B duplicates grouped
    assert all('text_redacted' in x for x in r['reports'])
    assert client.get('/dma/DMA-XXX-999').status_code == 404


def test_case_flow_with_audit(client):
    c = client.post('/cases', json={'dma_id': 'DMA-GUL-014', 'owner': 'coordinator.rahim'}).json()
    assert c['status'] == 'open' and c['owner'] == 'coordinator.rahim' and c['next_step']
    cid = c['case_id']
    # cannot assign without a target, cannot skip states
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
    assert audit[1]['from'] == 'open' and 'CREW-N1' in audit[1]['note']
    assert '01711234567' not in str(audit) and '[phone]' in audit[4]['note']     # PII redacted


def test_escalate_and_validation(client):
    cid = client.post('/cases', json={'dma_id': 'DMA-MDP-007', 'owner': 'analyst'}).json()['case_id']
    assert client.post(f'/cases/{cid}/transition', json={'to': 'escalated', 'actor': 'analyst'}).status_code == 200
    assert client.post('/cases', json={'dma_id': 'bad', 'owner': 'a'}).status_code == 422
    assert client.post(f'/cases/{cid}/transition', json={'to': 'assigned', 'actor': ''}).status_code == 422


def test_health(client):
    h = client.get('/health').json()
    assert h['components']['db'] == 'ok'
    assert h['components']['queue_source'] in ('mock', 'intel')
    assert 'DMA-MDP-007' in h['components']['pressure_feeds_not_live']
