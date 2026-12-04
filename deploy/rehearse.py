"""Demo rehearsal (PLAN 5:30-6:15): replays Scenario B and C exactly as docs/DEMO.md tells the presenter, through the
UI's /api proxy (the path the browser uses), and checks every number DEMO.md promises. Standard library only.

  python deploy/rehearse.py [http://localhost:5173] [rounds]      exit 0 = all checks passed
"""
import json
import sys
import time
import urllib.error
import urllib.request

UI = (sys.argv[1] if len(sys.argv) > 1 else 'http://localhost:5173').rstrip('/')
API = UI + '/api'
ROUNDS = int(sys.argv[2]) if len(sys.argv) > 2 else 2
failures = []


def call(method, path, body=None, base=None):
    req = urllib.request.Request((base or API) + path, method=method,
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={'Content-Type': 'application/json'})
    t = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            code = r.status
    except urllib.error.HTTPError as e:
        raw, code = e.read(), e.code
    ms = (time.perf_counter() - t) * 1000
    try:
        return code, json.loads(raw), ms
    except ValueError:
        return code, raw.decode(errors='replace'), ms


def check(label, ok, got):
    print(f"  {'PASS' if ok else 'FAIL'}  {label}: {got}")
    if not ok:
        failures.append(label)


def near(a, b, tol=0.011):
    return a is not None and abs(a - b) <= tol


def item(q, d):
    return next(i for i in q if i['dma_id'] == d)


def ev(o, field):
    return next((e for e in o['evidence'] if e['field'] == field), None)


def baseline():
    print('[baseline]')
    code, _, ms = call('POST', '/scenarios/reset')
    check('reset', code == 200, f'HTTP {code} {ms:.0f} ms')
    _, q, _ = call('GET', '/queue')
    check('rank 1 MDP-007 ~0.77', q[0]['dma_id'] == 'DMA-MDP-007' and near(q[0]['score'], 0.765), (q[0]['dma_id'], q[0]['score']))
    check('rank 2 GUL-014 ~0.71', q[1]['dma_id'] == 'DMA-GUL-014' and near(q[1]['score'], 0.711), (q[1]['dma_id'], q[1]['score']))
    g = item(q, 'DMA-GUL-014')
    check('GUL-014 suggested crew CREW-N1', 'CREW-N1' in json.dumps(g['factors'].get('crew_suggestion')), g['factors'].get('crew_suggestion'))
    check('GUL-014 night-flow uplift ~18%', near(g['factors'].get('night_flow_uplift_pct'), 18.1, 0.6), g['factors'].get('night_flow_uplift_pct'))
    check('GUL-014 WO-8831 ~13.4 d', g['factors'].get('wo_id') == 'WO-8831' and near(g['factors'].get('wo_age_days'), 13.4, 0.15),
          (g['factors'].get('wo_id'), g['factors'].get('wo_age_days')))
    m = item(q, 'DMA-MDP-007')
    check('MDP-007 multi-cause caveat', any('Multiple causes' in c for c in m['caveats']), m['caveats'][:1])


def scenario_b():
    print('[scenario B: report flood]')
    call('POST', '/scenarios/reset')
    code, r, ms = call('POST', '/scenarios/b/replay')
    check('replay B', code == 200, f'HTTP {code} {ms:.0f} ms')
    check('clock 2025-12-01 17:18Z', r['as_of'].startswith('2025-12-01T17:18'), r['as_of'])
    d = item(r['queue'], 'DMA-DHN-003')
    check('DHN-003 rank 4', d['rank'] == 4, d['rank'])
    check('DHN-003 review_required', d['review_required'], d['review_required'])
    check('DHN-003 confidence 0.45', near(d['confidence'], 0.45), d['confidence'])
    check('next step: verification / call-back', 'Needs verification' in d['next_step'] and 'call back' in d['next_step'], d['next_step'][:80])
    f = d['factors']
    check('10 messages, 6 unique', f.get('raw_reports_6h') == 10 and f.get('unique_reports_6h') == 6,
          (f.get('raw_reports_6h'), f.get('unique_reports_6h')))
    check('80% social', near(f.get('social_share'), 0.8), f.get('social_share'))
    check('rule F1 fired', 'F1' in f.get('rules_fired', []), f.get('rules_fired'))
    check('no crew suggested', not f.get('crew_suggestion'), f.get('crew_suggestion'))
    check('Bangla alert present', bool(d['alert_bn']) and any('ঀ' <= c <= '৿' for c in d['alert_bn']), d['alert_bn'][:40])
    _, det, _ = call('GET', '/dma/DMA-DHN-003')
    nf = [m['night_flow_kl_h'] for m in det['timeline']['metrics'] if m['ts'].startswith('2025-12-01')]
    check('metrics flat: night flow 12.4 on 12-01', nf and all(near(x, 12.4, 0.05) for x in nf), nf)
    _, rep, _ = call('GET', '/dma/DMA-DHN-003/reports')
    check('reports table: duplicate group of 5', any(g['size'] >= 5 for g in rep['dedup_groups']),
          sorted((g['size'] for g in rep['dedup_groups']), reverse=True)[:3])
    check('reports table: language label vs detected', all('detected_lang' in x for x in rep['reports']),
          sum(x['lang_label_mismatch'] for x in rep['reports']))
    # case: create, assign (human), acknowledge, audit
    code, c, _ = call('POST', '/cases', {'dma_id': 'DMA-DHN-003', 'owner': 'coordinator.demo'})
    check('case created (open, owner)', code == 201 and c['status'] == 'open' and c['owner'] == 'coordinator.demo', (code, c.get('case_id')))
    cid = c['case_id']
    _, c, _ = call('POST', f'/cases/{cid}/transition', {'to': 'assigned', 'actor': 'coordinator.demo', 'assigned_to': 'CREW-N1',
                                                         'note': 'call-back first'})
    _, c, _ = call('POST', f'/cases/{cid}/transition', {'to': 'acknowledged', 'actor': 'crew.lead.night'})
    _, audit, _ = call('GET', f'/cases/{cid}/audit')
    check('audit: open -> assigned -> acknowledged, owner kept', [a['to'] for a in audit] == ['open', 'assigned', 'acknowledged']
          and c['owner'] == 'coordinator.demo' and c['assigned_to'] == 'CREW-N1', [(a['actor'], a['to']) for a in audit])


def scenario_c():
    print('[scenario C: stale / offline pressure]')
    call('POST', '/scenarios/reset')
    _, base, _ = call('GET', '/queue')
    belief_before = item(base, 'DMA-GUL-014')['factors']['belief']
    code, r, ms = call('POST', '/scenarios/c/replay')
    check('replay C', code == 200, f'HTTP {code} {ms:.0f} ms')
    check('clock 2025-12-01 18:00Z', r['as_of'].startswith('2025-12-01T18:00'), r['as_of'])
    q = r['queue']
    g, m, d = item(q, 'DMA-GUL-014'), item(q, 'DMA-MDP-007'), item(q, 'DMA-DHN-003')
    check('GUL-014 stale, last live 14:32Z', g['freshness'] == {'pressure_status': 'stale', 'last_live_at': '2025-12-01T14:32:00Z'}, g['freshness'])
    check('MDP-007 offline, last live 10:05Z', m['freshness'] == {'pressure_status': 'offline', 'last_live_at': '2025-12-01T10:05:00Z'}, m['freshness'])
    check('DHN-003 live', d['freshness']['pressure_status'] == 'live', d['freshness'])
    for x, t in ((g, '2025-12-01T14:32'), (m, '2025-12-01T10:05')):
        check(f"{x['dma_id']} conf 0.45 + review + frozen at last live + no crew",
              near(x['confidence'], 0.45) and x['review_required'] and (x['rank_frozen_at'] or '').startswith(t)
              and not x['factors'].get('crew_suggestion'),
              (x['confidence'], x['review_required'], x['rank_frozen_at'], x['factors'].get('crew_suggestion')))
        check(f"{x['dma_id']} next step waits for feed", 'pressure feed recovers' in x['next_step'], x['next_step'][:70])
    check('GUL-014 belief 0.88 -> ~0.58', near(belief_before, 0.88, 0.01) and near(g['factors']['belief'], 0.58, 0.02),
          (belief_before, g['factors']['belief']))
    check('DHN-003 unchanged: conf 0.62, no review', near(d['confidence'], 0.62) and not d['review_required'], (d['confidence'], d['review_required']))
    _, det, _ = call('GET', '/dma/DMA-GUL-014')
    t = next(o for o in det['role_outputs'] if o['role'] == 'temporal')
    ts = {e['source_ts'] for e in t['evidence'] if e.get('source_ts')}
    check('evidence keeps original reading time (00:00Z), not replay time', any(s.startswith('2025-12-01T00:00') for s in ts)
          and not any(s.startswith('2025-12-01T18:00') for s in ts), sorted(ts)[:3])
    _, h, _ = call('GET', '/health')
    check('ops strip: GUL-014 + MDP-007 not live, DHN-003 live',
          {'DMA-GUL-014', 'DMA-MDP-007'} <= set(h['components']['pressure_feeds_not_live'])
          and 'DMA-DHN-003' not in h['components']['pressure_feeds_not_live'], h['components']['pressure_feeds_not_live'])


def main():
    code, html, _ = call('GET', '/', base=UI)
    check('UI served', code == 200 and '<div id="root">' in str(html), f'HTTP {code}')
    _, h, _ = call('GET', '/health')
    check('health ok via proxy', h['status'] == 'ok' and h['components']['queue_source'] == 'intel', (h['status'], h['components']['queue_source']))
    for n in range(1, ROUNDS + 1):
        print(f'\n===== round {n} =====')
        t = time.perf_counter()
        baseline(); scenario_b(); scenario_c()
        print(f'  round {n} took {time.perf_counter() - t:.1f} s')
    call('POST', '/scenarios/reset')
    _, cs, _ = call('GET', '/cases')
    print(f'\nNOTE: the rehearsal left {len(cs)} case(s) in the case DB (scenario reset does not delete cases). '
          'Before the live demo start clean:\n  docker compose -f deploy/docker-compose.yml down -v && '
          'docker compose -f deploy/docker-compose.yml up -d')
    print(f"\n{'ALL CHECKS PASSED' if not failures else f'{len(failures)} FAILED: ' + '; '.join(sorted(set(failures)))}")
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
