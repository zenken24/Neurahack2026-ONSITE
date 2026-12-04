"""FastAPI app. Run from the repo root:  uvicorn server.api.main:app --reload

Endpoints (docs/CONTRACT.md):
  GET /queue · GET /dma/{id} · GET /dma/{id}/reports · GET /map · GET /crews
  POST /ingest/{source} · POST /scenarios/{a..e}/replay · POST /scenarios/reset
  GET/POST /cases · POST /cases/{id}/transition · GET /cases/{id}/audit · GET /cases/export.csv
  GET /health · GET /metrics · GET /admin/fail · POST /admin/fail/{role|model|db}
"""
from __future__ import annotations

import csv
import io
import os
import time

import pandas as pd
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from . import obs
from .cases import CaseStore, DbDown, TransitionError
from .logs import log_event
from .models import AuditEntry, Case, CaseCreate, QueueItem, TransitionIn
from .state import FAIL_TARGETS, INGEST_SOURCES, MAX_INGEST_ROWS, ROLES, PlatformState

obs.setup_logging()

API_VERSION = 'api-0.2'
ADMIN_TOKEN = os.environ.get('ADMIN_TOKEN')          # optional; never hard-coded (§11 hygiene)

app = FastAPI(title='NRW / Leak Prioritization Command Platform', version=API_VERSION)
app.add_middleware(CORSMiddleware, allow_origins=os.environ.get('CORS_ORIGINS', 'http://localhost:5173').split(','),
                   allow_methods=['*'], allow_headers=['*'])

state = PlatformState()
cases = CaseStore()


def _versions() -> tuple[str, str]:
    q = state.queue()
    return (q[0]['model_version'], q[0]['policy_version']) if q else ('n/a', 'n/a')


@app.middleware('http')
async def observe(request: Request, call_next):
    t = time.perf_counter()
    try:
        resp = await call_next(request)
    except Exception:
        obs.HTTP_REQUESTS.labels(request.method, 'unhandled', '500').inc()
        raise
    route = getattr(request.scope.get('route'), 'path', 'unmatched')       # template, not raw path (low cardinality)
    obs.HTTP_REQUESTS.labels(request.method, route, str(resp.status_code)).inc()
    obs.HTTP_LATENCY.labels(request.method, route).observe(time.perf_counter() - t)
    mv, pv = _versions()
    resp.headers['X-Model-Version'] = mv
    resp.headers['X-Policy-Version'] = pv
    resp.headers['X-As-Of'] = state.as_of.isoformat()
    resp.headers['X-Queue-Source'] = state.queue_source
    return resp


@app.exception_handler(DbDown)
async def db_down(_, exc: DbDown):
    return JSONResponse({'detail': str(exc)}, status_code=503)


def _dma_or_404(dma_id: str):
    if dma_id not in state.master:
        raise HTTPException(404, f'unknown DMA {dma_id}')


def _admin(x_admin_token: str | None = Header(default=None)):
    if ADMIN_TOKEN and x_admin_token != ADMIN_TOKEN:
        raise HTTPException(403, 'admin token required')


# ---------------------------------------------------------------------------- queue / DMA / map
@app.get('/queue', response_model=list[QueueItem])
def get_queue():
    return state.queue()


@app.get('/dma/{dma_id}')
def get_dma(dma_id: str):
    _dma_or_404(dma_id)
    mv, pv = _versions()
    return {
        'dma': state.master[dma_id],
        'as_of': state.as_of.isoformat(),
        'queue_source': state.queue_source,
        'queue_item': state.queue_item(dma_id),
        'role_outputs': state.role_outputs(dma_id),
        'critical_sites': state.critical_sites(dma_id),
        'timeline': state.timeline(dma_id),
        'cases': cases.list(dma_id),
        'db': 'down' if cases.down else 'ok',
        'model_version': mv, 'policy_version': pv,
    }


@app.get('/dma/{dma_id}/reports')
def get_dma_reports(dma_id: str):
    _dma_or_404(dma_id)
    try:
        return state.dma_reports(dma_id)
    except Exception as e:
        log_event('role_failed', role='reports', error=repr(e))
        raise HTTPException(503, 'reports role unavailable')


@app.get('/map')
def get_map():
    return state.map_data()


@app.get('/crews')
def get_crews():
    """For the assign dropdown (crews.csv). Shown for human choice only; nothing is auto-dispatched."""
    return state.crews()


# ---------------------------------------------------------------------------- ingest / scenarios
@app.post('/ingest/{source}')
async def ingest(source: str, request: Request):
    """Body: text/csv (with header) or a JSON array of row objects. Returns {accepted, rejected[{row, reason}]}."""
    if source not in INGEST_SOURCES:
        raise HTTPException(404, f'unknown source {source!r}; expected one of {list(INGEST_SOURCES)}')
    body = await request.body()
    if len(body) > 5_000_000:
        raise HTTPException(413, 'payload too large')
    try:
        if 'json' in (request.headers.get('content-type') or ''):
            import json
            rows = json.loads(body or b'[]')
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                raise ValueError('expected a JSON array of objects')
            df = pd.DataFrame(rows).astype(object).where(lambda d: d.notna(), '').astype(str)
        else:
            df = pd.read_csv(io.BytesIO(body), dtype=str, keep_default_na=False)
    except Exception as e:
        raise HTTPException(400, f'unparseable body: {e}')
    if len(df) > MAX_INGEST_ROWS:
        raise HTTPException(413, f'too many rows (max {MAX_INGEST_ROWS})')
    try:
        return state.ingest(source, df)
    except RuntimeError as e:
        raise HTTPException(503, str(e))


@app.post('/scenarios/{letter}/replay')
def replay(letter: str):
    letter = letter.lower()
    if letter not in 'abcde' or len(letter) != 1:
        raise HTTPException(404, 'scenario must be one of a..e')
    try:
        res = state.replay(letter)
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    res['cases_updated'] = [cases.apply_work_order_merge(e)['case_id'] for e in res.pop('data_audit')
                            if e.get('action') == 'work_order_merge']
    res['queue'] = state.queue()
    return res


@app.post('/scenarios/reset')
def reset_scenarios():
    state.reset()
    return {'as_of': state.as_of.isoformat(), 'scenarios_applied': [], 'queue_source': state.queue_source}


# ---------------------------------------------------------------------------- cases
@app.get('/cases', response_model=list[Case])
def list_cases(dma_id: str | None = None):
    return cases.list(dma_id)


@app.get('/cases/export.csv')
def export_cases():
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(['case_id', 'dma_id', 'owner', 'assigned_to', 'status', 'ts', 'actor', 'action', 'from', 'to', 'note'])
    for c in cases.list():
        for a in c['audit']:
            w.writerow([c['case_id'], c['dma_id'], c['owner'], c['assigned_to'], c['status'],
                        a['ts'], a['actor'], a['action'], a['from'], a['to'], a['note']])
    return PlainTextResponse(buf.getvalue(), media_type='text/csv',
                             headers={'Content-Disposition': 'attachment; filename="case_audit.csv"'})


@app.post('/cases', response_model=Case, status_code=201)
def create_case(body: CaseCreate):
    _dma_or_404(body.dma_id)
    item = state.queue_item(body.dma_id)
    next_step = body.next_step or (item['next_step'] if item else 'Needs verification')
    return cases.create(body.dma_id, body.owner, next_step, body.note)


@app.post('/cases/{case_id}/transition', response_model=Case)
def transition_case(case_id: str, body: TransitionIn):
    try:
        return cases.transition(case_id, body.to, body.actor, body.note, body.assigned_to)
    except KeyError:
        raise HTTPException(404, f'unknown case {case_id}')
    except TransitionError as e:
        raise HTTPException(409, str(e))


@app.get('/cases/{case_id}/audit', response_model=list[AuditEntry])
def case_audit(case_id: str):
    c = cases.get(case_id)
    if c is None:
        raise HTTPException(404, f'unknown case {case_id}')
    return c['audit']


# ---------------------------------------------------------------------------- resilience toggles
def _fail_status() -> dict:
    return {'roles_down': sorted(state.disabled), 'model_down': state.model_down, 'db_down': cases.down,
            'queue_source': state.queue_source}


@app.get('/admin/fail')
def get_fail():
    return _fail_status()


@app.post('/admin/fail/{target}', dependencies=[Depends(_admin)])
def set_fail(target: str, on: bool = True):
    """Simulate a failure (on=true) or recover (on=false). target: a role, 'model' (rank() down) or 'db'."""
    if target not in FAIL_TARGETS:
        raise HTTPException(404, f'target must be one of {sorted(FAIL_TARGETS)}')
    if target == 'db':
        if on:
            cases.list()                  # warm the cache so reads keep working read-only
        cases.down = on
        obs.DB_UP.set(0 if on else 1)
    else:
        state.set_fail(target, on)
    obs.ADMIN_FAILS.labels(target, 'on' if on else 'off').inc()
    log_event('admin_fail', target=target, on=on)
    return _fail_status()


# ---------------------------------------------------------------------------- health / metrics
@app.get('/health')
def health():
    db_ok = cases.ping()
    obs.DB_UP.set(1 if db_ok else 0)
    q = state.queue()
    roles = {r: ('down' if (r in state.disabled or state.queue_source != 'intel') else 'ok') for r in ROLES}
    status = 'ok' if db_ok and state.queue_source == 'intel' and all(v == 'ok' for v in roles.values()) else 'degraded'
    return {
        'status': status,
        'version': API_VERSION,
        'as_of': state.as_of.isoformat(),
        'scenarios_applied': list(state.scenarios),
        'components': {
            'api': 'ok',
            'db': 'ok' if db_ok else 'down',
            'queue_source': state.queue_source,           # intel | snapshot (model down) | mock (intel unavailable)
            'last_good_rank_at': state.detail_at,
            'last_error': state.last_error,
            'roles': roles,
            'pressure_feeds_not_live': sorted(i['dma_id'] for i in q if i['freshness']['pressure_status'] != 'live'),
        },
    }


@app.get('/metrics')
def metrics():
    obs.DB_UP.set(1 if cases.ping() else 0)
    return Response(generate_latest(obs.REGISTRY), media_type=CONTENT_TYPE_LATEST)
