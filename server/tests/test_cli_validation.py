import json
import pathlib
import re

from server.ingest.cli import main
from server.intel import validation


def test_cli_ingest_rejects_and_exit_code(capsys):
    assert main(['ingest', 'dma_metrics', 'Data_Pack/samples/invalid_ingest.csv']) == 2
    out = json.loads(capsys.readouterr().out)
    assert out['accepted'] == 0 and len(out['rejected']) == 6
    assert main(['ingest', 'work_orders', 'Data_Pack/samples/work_orders.csv']) == 0


def test_cli_citizen_reports_and_holdout_partial(capsys):
    assert main(['ingest', 'citizen_reports', 'Data_Pack/scenarios/scenario_b_report_flood/citizen_reports_burst.csv']) == 0
    assert json.loads(capsys.readouterr().out)['accepted'] == 10
    assert main(['ingest', 'dma_metrics', 'Data_Pack/samples/holdout_injection.csv', '--partial']) == 0


def test_cli_scenario_replay_json(capsys):
    assert main(['scenario', 'c', '--json']) == 0
    q = json.loads(capsys.readouterr().out)
    assert len(q) == 8 and {i['dma_id'] for i in q if i['rank_frozen_at']} == {'DMA-GUL-014', 'DMA-MDP-007'}


def test_validation_all_labelled_rows_pass_and_scenarios_hold():
    df, s = validation.temporal_vs_ground_truth()
    assert s['passed'] == s['rows'] and s['recall'] == 1.0
    assert all(c['ok'] for c in validation.scenario_checklist())
    r = validation.reports_validation()
    assert r['links_recovered'] == r['labelled_dup_links'] and r['hint_free_mapping']['wrong'] == 0


def test_only_validation_and_ingest_touch_ground_truth_labels():
    allowed = {'validation.py', 'temporal.py'}                       # temporal only DROPS the column
    for f in pathlib.Path('server/intel').glob('*.py'):
        txt = f.read_text()
        if f.name not in allowed:
            assert not re.search(r"""['\"]ground_truth""", txt), f.name     # column access, not docstring mentions
        if f.name not in ('validation.py', 'robustness.py'):          # both are offline-only
            assert not re.search(r'import validation|from \.validation|intel\.validation', txt), f.name


def test_ranker_never_imports_the_offline_modules():
    import server.intel.ranker as r
    src = pathlib.Path(r.__file__).read_text()
    assert 'robustness' not in src and 'validation' not in src


def test_hard_episodes_and_sweep_smoke():
    from server.intel import robustness
    lv, kinds = robustness.hard_validation(n=4)
    assert set(lv['difficulty']) == {'easy', 'medium', 'hard'} and (lv['precision'] >= 0.9).all()
    assert set(kinds['kind']) >= {'leak_under_billing', 'leak_plus_heat', 'physical_leak'}
    sw = robustness.parameter_sweep(draws=3)
    assert len(sw) == 6 and all(int(h.split('/')[0]) >= 2 for h in sw['held'])        # restores params afterwards
    from server.intel import fusion
    assert fusion.PARAMS['clean_N'] == 0.75
