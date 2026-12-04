"""Command line for ingest, scenario replay and validation (PDF section 9: "using a CLI, an API, or a file watcher").

  python -m server.ingest.cli ingest dma_metrics Data_Pack/samples/invalid_ingest.csv
  python -m server.ingest.cli ingest citizen_reports Data_Pack/scenarios/scenario_b_report_flood/citizen_reports_burst.csv
  python -m server.ingest.cli scenario b            # apply scenario B, re-rank, print the queue   (a..e)
  python -m server.ingest.cli scenario c --json     # full queue JSON
  python -m server.ingest.cli validate              # offline validation -> docs/VALIDATION.md

Rejected rows are printed with their reason and logged to stderr (report text is redacted).
"""
from __future__ import annotations

import argparse
import json
import logging
import sys

import pandas as pd

from .validate import SOURCES, ingest_csv
from ..intel.text_norm import redact


def _ids():
    return set(pd.read_csv('Data_Pack/samples/dma_master.csv')['dma_id'])


def cmd_ingest(a) -> int:
    ids = _ids()
    if a.source == 'citizen_reports':
        from ..intel.reports import validate_reports
        df = pd.read_csv(a.file, dtype=str, keep_default_na=False)
        ok, rej = validate_reports(df, ids)
        res = {'accepted': len(ok), 'rejected': [{'row': r.get('report_id'), 'reason': redact(r['reason'])} for r in rej]}
        for r in res['rejected']:
            logging.getLogger('ingest').warning('ingest reject source=citizen_reports row=%s reason=%s', r['row'], r['reason'])
    else:
        r = ingest_csv(a.source, a.file, ids, partial=a.partial)
        res = {'accepted': r['accepted'], 'rejected': r['rejected']}
    print(json.dumps(res, indent=1, default=str))
    return 0 if not res['rejected'] else 2


def cmd_scenario(a) -> int:
    from ..intel import apply_scenario, load_state, rank
    st, as_of = apply_scenario(load_state(), a.letter)
    q = rank(st, as_of)
    if a.json:
        print(json.dumps(q, indent=1, ensure_ascii=False, default=str))
        return 0
    print(f"scenario {a.letter.upper()}  as_of={as_of}  feeds={ {d: f['feed_status'] for d, f in st.feed.items()} or 'n/a'}")
    print(f"{'#':>2} {'DMA':12} {'score':>5} {'conf':>5} {'review':6} {'queue_state':26} next step")
    for i in q:
        print(f"{i['rank']:>2} {i['dma_id']:12} {i['score']:5.2f} {i['confidence']:5.2f} {str(i['review_required']):6} {i['factors']['queue_state']:26} {i['next_step'][:70]}")
    for au in st.audit:
        print('audit:', json.dumps(au, default=str))
    return 0


def cmd_validate(a) -> int:
    from ..intel.validation import main
    return main() or 0


def main(argv=None) -> int:
    logging.basicConfig(level=logging.WARNING, format='%(levelname)s %(name)s %(message)s', stream=sys.stderr)
    p = argparse.ArgumentParser(prog='server.ingest.cli')
    sub = p.add_subparsers(dest='cmd', required=True)
    i = sub.add_parser('ingest'); i.add_argument('source', choices=sorted(SOURCES) + ['citizen_reports']); i.add_argument('file')
    i.add_argument('--partial', action='store_true', help='dma_metrics: only dma_id, ts, night_flow required (holdout file)')
    i.set_defaults(fn=cmd_ingest)
    s = sub.add_parser('scenario'); s.add_argument('letter', choices=list('abcdeABCDE')); s.add_argument('--json', action='store_true')
    s.set_defaults(fn=cmd_scenario)
    v = sub.add_parser('validate'); v.set_defaults(fn=cmd_validate)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == '__main__':
    sys.exit(main())
