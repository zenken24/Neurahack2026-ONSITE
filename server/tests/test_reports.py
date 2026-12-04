"""Tests for Role 3 (citizen reports). Run: python -m pytest server/tests -q"""
import pandas as pd
import pytest

from server.intel.reports import load_pack, run_reports_role, DmaLocator, IssueClassifier, REPORT_CONF_CAP
from server.intel.text_norm import detect_language, redact, match_key

BURST = 'Data_Pack/scenarios/scenario_b_report_flood/citizen_reports_burst.csv'


@pytest.fixture(scope='module')
def pack():
    return load_pack()


def _out(res, dma):
    return next(o for o in res['role_outputs'] if o['dma_id'] == dma)


def _ev(o, field):
    return next(e['value'] for e in o['evidence'] if e['field'] == field)


def test_scenario_b_dedup_and_no_overcertainty(pack):
    rep, gaz, master, geo = load_pack(extra_reports=[BURST])
    res = run_reports_role(rep, gaz, master, geo)
    o = _out(res, 'DMA-DHN-003')
    assert _ev(o, 'raw_reports_6h') == 10
    assert _ev(o, 'unique_reports_6h') == 6          # 4 copies of the same post collapsed
    assert 'viral_suspect' in o['flags'] and 'verification_first' in o['flags']
    assert o['confidence'] <= 0.5                     # flood must NOT give high certainty
    assert o['score'] > _out(res, 'DMA-GUL-014')['score']   # still the top report signal
    assert 'DMA-DHN-003' in res['alerts_bn']


def test_text_similarity_dedup_without_duplicate_of(pack):
    rep, gaz, master, geo = load_pack(extra_reports=[BURST])
    rep['duplicate_of'] = ''                          # drop the explicit links (only some rows have them)
    res = run_reports_role(rep, gaz, master, geo)
    canon = {r['report_id']: r['canonical_id'] for r in res['annotated']}
    for rid in ['RPT-B-0002', 'RPT-B-0008', 'RPT-B-0010']:
        assert canon[rid] == 'RPT-B-0001'


def test_reports_confidence_is_capped(pack):
    rep, gaz, master, geo = load_pack(extra_reports=[BURST])
    res = run_reports_role(rep, gaz, master, geo)
    assert all(o['confidence'] <= REPORT_CONF_CAP for o in res['role_outputs'])


def test_landmark_matching_bn_en_banglish(pack):
    _, gaz, master, geo = pack
    loc = DmaLocator(gaz, master, geo)
    assert loc.gazetteer('ধানমন্ডি ২৭-এ পানি নেই')[0] == 'DMA-DHN-003'      # Bangla + case suffix
    assert loc.gazetteer('beribadhe pani nai')[0] == 'DMA-GUL-014'            # Banglish + suffix
    assert loc.gazetteer('বেড়িবাধে চাপ কম')[0] == 'DMA-GUL-014'             # spelling without chandrabindu
    assert loc.gazetteer('Mirpur 12 e pani kom')[0] == 'DMA-MDP-019'


def test_ambiguous_place_goes_to_review(pack):
    _, gaz, master, geo = pack
    loc = DmaLocator(gaz, master, geo)
    dma, _, reasons = loc.gazetteer('Mirpur e pani nai')       # Mirpur-10 or Mirpur-12?
    assert dma is None and reasons and reasons[0].startswith('ambiguous_place')
    r = loc.locate({'text': 'Mirpur e pani nai', 'landmark': None, 'dma_id_hint': None, 'lat': None, 'lon': None})
    assert r['dma_id'] is None and r['review']


def test_geo_fallback_and_hint_conflict(pack):
    _, gaz, master, geo = pack
    loc = DmaLocator(gaz, master, geo)
    r = loc.locate({'text': 'pani nai', 'landmark': None, 'dma_id_hint': None, 'lat': 23.7568, 'lon': 90.3685})
    assert r['dma_id'] == 'DMA-GUL-014' and r['dma_method'] == 'geo'
    r = loc.locate({'text': 'Motijheel e pani nai', 'landmark': None, 'dma_id_hint': 'DMA-GUL-014', 'lat': None, 'lon': None})
    assert r['dma_conf'] == 0.5 and any('hint_conflicts_landmark' in x for x in r['review'])


def test_invalid_rows_rejected_and_bad_hint_cleared(pack):
    rep, gaz, master, geo = pack
    bad = pd.DataFrame([
        dict(report_id='X1', ts='not-a-time', channel='app', text='pani nai', language='bn'),
        dict(report_id='X2', ts='2025-12-01T10:00:00Z', channel='fax', text='pani nai', language='bn'),
        dict(report_id='X3', ts='2025-12-01T10:00:00Z', channel='app', text='', language='en'),
        dict(report_id='X4', ts='2025-12-01T10:00:00Z', channel='app', text='Jatrabari pani nai', language='en',
             dma_id_hint='DMA-XXX-999'),
    ])
    res = run_reports_role(pd.concat([rep, bad], ignore_index=True), gaz, master, geo)
    reasons = {r['report_id']: r['reason'] for r in res['rejected']}
    assert set(reasons) == {'X1', 'X2', 'X3'}
    x4 = next(r for r in res['annotated'] if r['report_id'] == 'X4')
    assert x4['dma_id'] == 'DMA-JTR-002' and x4['dma_method'] == 'gazetteer_text'


def test_issue_classifier():
    c = IssueClassifier()
    assert c('পাইপ ফেটে রাস্তায় পানি')[0] == 'leak'
    assert c('Dhanmondi road e matro trickle')[0] == 'low_pressure'
    assert c('ধানমন্ডি ২৭-এ পানি নেই')[0] == 'no_water'
    assert c('help dhanmondi water')[0] == 'unspecified'


def test_language_detection_and_redaction():
    assert detect_language('Mirpur 10 e shower e pani kom') == 'banglish'   # labelled "en" in the pack
    assert detect_language('Low pressure near Beribadh WASA line') == 'en'
    assert detect_language('বেড়িবাধে পানি আসে না') == 'bn'
    assert '[phone]' in redact('call me 01712345678 pani nai')
    assert match_key('ধানমন্ডি ২৭') .startswith('ধানমন্ডি 27')
