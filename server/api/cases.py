"""Case workflow (T9): human-owned cases, explicit state machine, append-only audit in SQLite.

No auto-dispatch: a case is only created and moved by a named human `actor`.
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from datetime import datetime, timezone

from server.intel.text_norm import redact

from . import obs
from .logs import log_event

# open -> assigned -> acknowledged -> in_progress -> resolved -> closed, plus escalated from any open step
TRANSITIONS: dict[str, set[str]] = {
    'open':         {'assigned', 'escalated', 'resolved'},      # resolved = documented false positive
    'assigned':     {'assigned', 'acknowledged', 'escalated'},  # assigned -> assigned = reassign
    'acknowledged': {'assigned', 'in_progress', 'escalated'},
    'in_progress':  {'resolved', 'escalated'},
    'escalated':    {'assigned', 'in_progress', 'resolved'},
    'resolved':     {'closed', 'in_progress'},                  # in_progress = reopen
    'closed':       set(),
}
ACTION = {'assigned': 'assign', 'acknowledged': 'acknowledge', 'in_progress': 'start',
          'escalated': 'escalate', 'resolved': 'resolve', 'closed': 'close'}


class TransitionError(ValueError):
    pass


class DbDown(RuntimeError):
    """Case DB unreachable: reads come from the cached snapshot, writes are refused (read-only mode)."""


def _now() -> str:
    # Audit time = when the human acted (wall clock). Ranking uses the scenario clock (as_of) instead.
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


class CaseStore:
    def __init__(self, path: str | None = None):
        self.path = path or os.environ.get('NRW_DB_PATH', 'var/nrw.db')
        if self.path != ':memory:':
            os.makedirs(os.path.dirname(self.path) or '.', exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.down = False                 # /admin/fail/db (simulated outage)
        self.cache: dict[str, dict] = {}  # last good read of every case -> served read-only when the DB is down
        with self.lock, self.db:
            self.db.executescript('''
            CREATE TABLE IF NOT EXISTS cases (
              case_id TEXT PRIMARY KEY, dma_id TEXT NOT NULL, owner TEXT NOT NULL,
              assigned_to TEXT, status TEXT NOT NULL, next_step TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS audit (
              id INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT NOT NULL REFERENCES cases(case_id),
              ts TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
              from_status TEXT, to_status TEXT, note TEXT NOT NULL DEFAULT '');
            ''')

    # ------------------------------------------------------------------ helpers
    def ping(self) -> bool:
        if self.down:
            return False
        try:
            with self.lock:
                self.db.execute('SELECT 1').fetchone()
            return True
        except sqlite3.Error:
            return False

    def _audit(self, case_id, actor, action, frm, to, note):
        self.db.execute('INSERT INTO audit(case_id, ts, actor, action, from_status, to_status, note) '
                        'VALUES (?,?,?,?,?,?,?)', (case_id, _now(), actor, action, frm, to, redact(note)))

    def _row(self, case_id) -> dict | None:
        r = self.db.execute('SELECT * FROM cases WHERE case_id=?', (case_id,)).fetchone()
        if r is None:
            return None
        audit = [{'ts': a['ts'], 'actor': a['actor'], 'action': a['action'], 'from': a['from_status'],
                  'to': a['to_status'], 'note': a['note']}
                 for a in self.db.execute('SELECT * FROM audit WHERE case_id=? ORDER BY id', (case_id,))]
        return {**dict(r), 'audit': audit}

    # ------------------------------------------------------------------ API
    def _check(self, write: bool):
        if self.down:
            raise DbDown('case DB unavailable: read-only mode (cached snapshot)' if write else 'case DB unavailable')

    def _retry(self, fn, tries: int = 3):
        """Retry transient SQLite errors (locked/busy) before giving up."""
        for n in range(tries):
            try:
                return fn()
            except sqlite3.OperationalError:
                if n == tries - 1:
                    raise
                time.sleep(0.05 * (n + 1))

    def list(self, dma_id: str | None = None) -> list[dict]:
        if self.down:
            return [c for _, c in sorted(self.cache.items()) if not dma_id or c['dma_id'] == dma_id]
        with self.lock:
            q, args = 'SELECT case_id FROM cases', ()
            if dma_id:
                q, args = q + ' WHERE dma_id=?', (dma_id,)
            ids = [r[0] for r in self._retry(lambda: self.db.execute(q + ' ORDER BY case_id', args).fetchall())]
            rows = [self._row(i) for i in ids]
            self.cache.update({r['case_id']: r for r in rows})
            return rows

    def get(self, case_id: str) -> dict | None:
        if self.down:
            return self.cache.get(case_id)
        with self.lock:
            r = self._retry(lambda: self._row(case_id))
            if r:
                self.cache[case_id] = r
            return r

    def create(self, dma_id: str, owner: str, next_step: str, note: str = '', actor: str | None = None) -> dict:
        self._check(write=True)
        with self.lock, self.db:
            n = self.db.execute('SELECT COUNT(*) FROM cases').fetchone()[0] + 1
            case_id = f'CASE-{n:04d}'
            self.db.execute('INSERT INTO cases(case_id, dma_id, owner, assigned_to, status, next_step) '
                            'VALUES (?,?,?,?,?,?)', (case_id, dma_id, owner, None, 'open', next_step))
            self._audit(case_id, actor or owner, 'create', None, 'open', note)
        log_event('case_created', case_id=case_id, dma_id=dma_id, owner=owner)
        obs.CASE_EVENTS.labels('create').inc()
        return self.get(case_id)

    def transition(self, case_id: str, to: str, actor: str, note: str = '', assigned_to: str | None = None) -> dict:
        self._check(write=True)
        with self.lock, self.db:
            row = self.db.execute('SELECT * FROM cases WHERE case_id=?', (case_id,)).fetchone()
            if row is None:
                raise KeyError(case_id)
            frm = row['status']
            if to not in TRANSITIONS[frm]:
                raise TransitionError(f'illegal transition {frm} -> {to}; allowed: {sorted(TRANSITIONS[frm])}')
            if to == 'assigned' and not assigned_to:
                raise TransitionError('assigned_to is required to assign a case')
            new_assignee = assigned_to if to == 'assigned' else row['assigned_to']
            self.db.execute('UPDATE cases SET status=?, assigned_to=? WHERE case_id=?', (to, new_assignee, case_id))
            if to == 'assigned' and assigned_to:
                note = f'assigned to {assigned_to}' + (f'; {note}' if note else '')
            self._audit(case_id, actor, ACTION[to], frm, to, note)
        log_event('case_transition', case_id=case_id, actor=actor, frm=frm, to=to, assigned_to=new_assignee)
        obs.CASE_EVENTS.labels(ACTION[to]).inc()
        return self.get(case_id)

    def apply_work_order_merge(self, entry: dict) -> dict:
        """Scenario E: a work order was merged by wo_id (A: intel.apply_scenario). Record it on the DMA's open case,
        PRESERVING the case owner; create the case (owner = the work order's owner) if none is open.
        This is a data merge from the work-order system, logged as actor system:work_order_update."""
        self._check(write=True)
        dma_id = entry['dma_id']
        with self.lock, self.db:
            row = self.db.execute("SELECT * FROM cases WHERE dma_id=? AND status!='closed' ORDER BY case_id LIMIT 1",
                                  (dma_id,)).fetchone()
        if row is None:
            c = self.create(dma_id, entry.get('owner') or 'unassigned', 'Monitor metrics after repair',
                            f"opened from work order {entry['wo_id']}", actor=entry.get('actor') or 'system:work_order_update')
            row_id, frm = c['case_id'], c['status']
        else:
            row_id, frm = row['case_id'], row['status']
        to = 'closed' if entry.get('to') == 'closed' else frm
        note = (f"{entry['wo_id']} {entry.get('from')} -> {entry.get('to')}; closed_at {entry.get('ts')}; "
                f"resolution {entry.get('resolution_code')}; notes: {entry.get('note') or ''}")
        with self.lock, self.db:
            self.db.execute('UPDATE cases SET status=? WHERE case_id=?', (to, row_id))
            self._audit(row_id, entry.get('actor') or 'system:work_order_update', 'work_order_merge', frm, to, note)
        log_event('case_work_order_merge', case_id=row_id, wo_id=entry['wo_id'], frm=frm, to=to)
        obs.CASE_EVENTS.labels('work_order_merge').inc()
        return self.get(row_id)
