"""FastAPI app (T7 + T9). Run: uvicorn server.api.main:app --reload   (from the repo root)

Implemented: GET /queue, GET /dma/{id}, GET /dma/{id}/reports, GET/POST /cases, POST /cases/{id}/transition,
GET /cases/{id}/audit, GET /health. Still to come: /ingest, /scenarios replay (T10), /metrics + /admin/fail (T12).
"""
from __future__ import annotations

import logging
import os

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware

from .cases import CaseStore, TransitionError
from .logs import log_event
from .models import AuditEntry, Case, CaseCreate, QueueItem, TransitionIn
from .state import ROLES, PlatformState

logging.basicConfig(level=os.environ.get('LOG_LEVEL', 'INFO'), format='%(message)s')

API_VERSION = 'api-0.1'
DMA_RE = r'^DMA-[A-Z]{3}-[0-9]{3}$'

app = FastAPI(title='NRW / Leak Prioritization Command Platform', version=API_VERSION)
app.add_middleware(CORSMiddleware, allow_origins=os.environ.get('CORS_ORIGINS', 'http://localhost:5173').split(','),
                   allow_methods=['*'], allow_headers=['*'])

state = PlatformState()
cases = CaseStore()


def _versions() -> tuple[str, str]:
    q = state.queue()
    return (q[0]['model_version'], q[0]['policy_version']) if q else ('n/a', 'n/a')


@app.middleware('http')
async def version_headers(request: Request, call_next):
    resp = await call_next(request)
    mv, pv = _versions()
    resp.headers['X-Model-Version'] = mv
    resp.headers['X-Policy-Version'] = pv
    resp.headers['X-As-Of'] = state.as_of.isoformat()
    return resp


def _dma_or_404(dma_id: str):
    if dma_id not in state.master:
        raise HTTPException(404, f'unknown DMA {dma_id}')


# ---------------------------------------------------------------------------- queue / DMA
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
        'queue_item': state.queue_item(dma_id),
        'role_outputs': state.role_outputs(dma_id),
        'critical_sites': state.critical_sites(dma_id),
        'timeline': state.timeline(dma_id),
        'cases': cases.list(dma_id),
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


@app.get('/crews')
def get_crews():
    """For the assign dropdown (crews.csv). Shown for human choice only; nothing is auto-dispatched."""
    return state.crews


# ---------------------------------------------------------------------------- cases
@app.get('/cases', response_model=list[Case])
def list_cases(dma_id: str | None = None):
    return cases.list(dma_id)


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


# ---------------------------------------------------------------------------- health
@app.get('/health')
def health():
    db_ok = cases.ping()
    q = state.queue()
    stale = sorted(i['dma_id'] for i in q if i['freshness']['pressure_status'] != 'live')
    missing = sorted({r for i in q for r in i['roles_missing']})
    status = 'ok' if db_ok and state.queue_source == 'intel' and not stale else 'degraded'
    return {
        'status': status,
        'version': API_VERSION,
        'as_of': state.as_of.isoformat(),
        'components': {
            'api': 'ok',
            'db': 'ok' if db_ok else 'down',
            'queue_source': state.queue_source,           # 'mock' until intel.rank() exists
            'roles': {r: ('down' if r in missing else 'ok') for r in ROLES},
            'pressure_feeds_not_live': stale,
        },
    }
