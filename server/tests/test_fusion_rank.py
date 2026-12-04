import json
import pathlib
import re

import numpy as np
import pandas as pd
import pytest

from server.intel import fusion, impact
from server.intel.ranker import rank, rank_detail
from server.intel.state import BASE_CLOCK, apply_scenario, load_state, merge_work_order_update

QUEUE_KEYS = {'rank', 'dma_id', 'score', 'confidence', 'review_required', 'patterns', 'role_scores', 'roles_missing',
              'factors', 'impact', 'next_step', 'caveats', 'freshness', 'rank_frozen_at', 'model_version',
              'policy_version', 'alert_bn'}


@pytest.fixture(scope='module')
def st():
    return load_state()


def by(q, d):
    return next(i for i in q if i['dma_id'] == d)


# ---------------------------------------------------------------- Dempster-Shafer maths
def test_ds_discount_and_combine_properties():
    m = fusion.Mass(0.6, 0.0, 0.4)
    assert fusion.discount(m, 1.0) == m and fusion.discount(m, 0.0) == fusion.VACUOUS
    c, K = fusion.combine(m, fusion.VACUOUS)
    assert K == 0 and c == pytest.approx(m)                                   # vacuous changes nothing
    c, K = fusion.combine(fusion.Mass(0.8, 0, 0.2), fusion.Mass(0, 0.8, 0.2))
    assert K == pytest.approx(0.64) and sum(c) == pytest.approx(1.0)          # conflict is measured
    c, K = fusion.combine(fusion.Mass(1, 0, 0), fusion.Mass(0, 1, 0))
    assert K == 1.0 and c == fusion.VACUOUS                                   # total conflict says nothing


def test_no_reports_is_vacuous_not_a_gap_and_no_pressure_event_is_not_no_loss():
    assert fusion.reports_mass({'score': 0.0}) == fusion.VACUOUS
    assert fusion.hydraulic_mass({'score': 0.0, 'flags': []}).N == 0.0
    assert fusion.hydraulic_mass({'score': 0.0, 'flags': ['repair_confirmed']}).N > 0     # a confirmed repair is evidence


# ---------------------------------------------------------------- AHP + impact
def test_ahp_weights_consistent_and_explicit():
    assert impact.CONSISTENCY_RATIO < 0.1 and sum(impact.WEIGHTS.values()) == pytest.approx(1.0)
    assert impact.WEIGHTS['belief'] == max(impact.WEIGHTS.values())


def test_critical_sites_within_400m(st):
    s = impact.critical_sites('DMA-GUL-014', st.master, st.sites, st.boundaries)
    assert {x['site_id'] for x in s} == {'SITE-001', 'SITE-002'} and s[0]['site_type'] == 'clinic'
    assert [x['site_id'] for x in impact.critical_sites('DMA-DHN-003', st.master, st.sites, st.boundaries)] == ['SITE-003']


# ---------------------------------------------------------------- rank(): contract + scenarios
def test_base_queue_contract_and_order(st):
    q = rank(st, BASE_CLOCK)
    assert len(q) == 8 and [i['rank'] for i in q] == list(range(1, 9))
    assert all(QUEUE_KEYS <= set(i) for i in q)
    assert [i['dma_id'] for i in q[:2]] == ['DMA-MDP-007', 'DMA-GUL-014']
    json.dumps(q, default=str)                                                  # serialisable for the API
    g = by(q, 'DMA-GUL-014')
    assert g['factors']['night_flow_uplift_pct'] > 15 and g['factors']['wo_id'] == 'WO-8831'
    assert abs(g['factors']['wo_age_days'] - 13.4) < 0.1
    assert {x['site_id'] for x in g['impact']['critical_sites_400m']} == {'SITE-001', 'SITE-002'}


def test_only_two_dispatch_slots_and_never_auto_dispatch(st):
    q = rank(st, BASE_CLOCK)
    disp = [i for i in q if i['factors']['queue_state'] == 'dispatchable']
    assert len(disp) <= 2 and all(i['factors']['crew_suggestion'] == 'CREW-N1' for i in disp)
    assert all(not (i['review_required'] and i['factors']['crew_suggestion']) for i in q)


def test_scenario_a_billing_artifact_not_a_leak(st):
    s, ao = apply_scenario(st, 'a')
    j = by(rank(s, ao), 'DMA-JTR-002')
    assert j['factors']['belief'] < 0.1 and 'F3' in j['factors']['rules_fired']
    assert 'billing' in j['next_step'].lower() and any('artefact' in c or 'artifact' in c for c in j['caveats'])


def test_scenario_b_reports_vs_flat_metrics_verification_first(st):
    s, ao = apply_scenario(st, 'b')
    d = by(rank(s, ao), 'DMA-DHN-003')
    assert d['review_required'] and 'F1' in d['factors']['rules_fired'] and d['confidence'] < 0.5
    assert 'verification' in d['next_step'].lower() and d['factors']['unique_reports_6h'] == 6
    assert d['factors']['raw_reports_6h'] == 10 and d['alert_bn']
    assert d['factors']['queue_state'] == 'review_first' and d['factors']['crew_suggestion'] is None


def test_scenario_c_degraded_no_high_confidence_frozen_rank(st):
    s, ao = apply_scenario(st, 'c')
    q = rank(s, ao)
    for dma, last in (('DMA-GUL-014', '2025-12-01T14:32:00Z'), ('DMA-MDP-007', '2025-12-01T10:05:00Z')):
        i = by(q, dma)
        assert i['confidence'] <= 0.45 and i['review_required'] and i['factors']['confidence_label'] == 'low'
        assert i['rank_frozen_at'] == last and i['freshness']['pressure_status'] in ('stale', 'offline')
        assert i['factors']['crew_suggestion'] is None                          # no auto-dispatch
        assert 'verif' in i['next_step'].lower() and 'monitor' not in i['next_step'].lower()   # lesson 5
    d = by(q, 'DMA-DHN-003')
    assert d['freshness']['pressure_status'] == 'live' and not d['review_required']
    assert by(q, 'DMA-GUL-014')['factors']['belief'] < by(rank(st, BASE_CLOCK), 'DMA-GUL-014')['factors']['belief']


def test_scenario_d_multi_cause(st):
    s, ao = apply_scenario(st, 'd')
    m = by(rank(s, ao), 'DMA-MDP-007')
    assert 'F5' in m['factors']['rules_fired'] and any('Multiple causes' in c for c in m['caveats'])
    assert {'night_flow_uplift', 'demand_surge'} <= {p['type'] for p in m['patterns']}


def test_scenario_e_closure_refreshes_rank_and_keeps_owner(st):
    before = by(rank(st, BASE_CLOCK), 'DMA-GUL-014')
    s, ao = apply_scenario(st, 'e')
    after = by(rank(s, ao), 'DMA-GUL-014')
    assert after['factors']['belief'] < 0.2 < before['factors']['belief'] and after['rank'] > before['rank']
    assert 'repair_confirmed' in {p['type'] for p in after['patterns']}
    wo = s.work_orders.set_index('wo_id').loc['WO-8831']
    assert wo.status == 'closed' and wo.assignee_role == 'crew_lead_night' and wo.resolution_code == 'leak_repaired'
    a = s.audit[-1]
    assert a['from'] == 'open' and a['to'] == 'closed' and a['owner'] == 'crew_lead_night' and a['resolution_code']
    assert st.work_orders.set_index('wo_id').loc['WO-8831'].status == 'open'     # input state not mutated


def test_merge_unknown_work_order_raises(st):
    with pytest.raises(KeyError):
        merge_work_order_update(st.work_orders, {'wo_id': 'WO-0', 'status': 'closed'})


# ---------------------------------------------------------------- resilience
def test_one_role_down_fuses_the_rest_and_surfaces_the_gap(st):
    s = st.copy(); s.disabled = {'temporal'}
    q = rank(s, BASE_CLOCK)
    g = by(q, 'DMA-GUL-014')
    assert g['roles_missing'] == ['temporal'] and g['role_scores']['temporal'] is None
    assert 'F6' in g['factors']['rules_fired'] and g['review_required'] and any('unavailable' in c for c in g['caveats'])
    assert g['confidence'] < by(rank(st, BASE_CLOCK), 'DMA-GUL-014')['confidence']
    assert not st.disabled


def test_citizen_role_down_does_not_crash_scenario_b(st):
    s, ao = apply_scenario(st, 'b'); s.disabled = {'reports'}
    d = by(rank(s, ao), 'DMA-DHN-003')
    assert d['roles_missing'] == ['reports'] and d['factors']['belief'] < 0.1


def test_impact_down_uses_fallback_ranker_and_manual_review(st):
    s = st.copy(); s.disabled = {'impact'}
    q = rank(s, BASE_CLOCK)
    assert all(i['review_required'] and i['factors']['ranker'] == 'fallback' and 'impact' in i['roles_missing'] for i in q)
    assert [i['dma_id'] for i in q[:2]] == ['DMA-MDP-007', 'DMA-GUL-014']


def test_stale_or_missing_data_is_never_high_confidence(st):
    for L in 'abcde':
        s, ao = apply_scenario(st, L)
        for i in rank(s, ao):
            if (i['factors']['pressure_sensor'] and i['freshness']['pressure_status'] in ('stale', 'offline')) or 'F2' in i['factors']['rules_fired']:
                assert i['confidence'] < 0.7 and i['factors']['confidence_label'] != 'high' and i['review_required']


# ---------------------------------------------------------------- guardrails
def test_ground_truth_never_changes_the_ranking(st):
    s = st.copy(); s.metrics = s.metrics.copy(); s.metrics['ground_truth_tag'] = 'physical_leak_onset'
    assert [(i['dma_id'], i['score']) for i in rank(s, BASE_CLOCK)] == [(i['dma_id'], i['score']) for i in rank(st, BASE_CLOCK)]


def test_clock_is_the_argument_not_the_wall_clock(st):
    with pytest.raises(ValueError):
        rank(st, None)
    early = rank(st, '2025-11-29T12:00:00Z')                                    # data after as_of is invisible
    assert by(early, 'DMA-GUL-014')['factors']['belief'] < 0.5
    for f in pathlib.Path('server/intel').glob('*.py'):
        assert not re.search(r'datetime\.now|Timestamp\.now|time\.time\(', f.read_text()), f


def test_wording_never_accuses(st):
    bad = re.compile(r'theft|illegal|proof|stealing', re.I)
    for L in 'abcde':
        s, ao = apply_scenario(st, L)
        for i in rank(s, ao):
            assert not bad.search(json.dumps(i, default=str, ensure_ascii=False)), i['dma_id']


def test_rank_detail_exposes_role_outputs_for_the_dma_page(st):
    d = rank_detail(st, BASE_CLOCK)
    assert set(d['roles']) == {'temporal', 'hydraulic', 'reports', 'impact'}
    assert d['roles']['temporal']['DMA-GUL-014']['role'] == 'temporal'
