"""Case workflow (T9): human-owned cases, explicit state machine, append-only audit in SQLite.

No auto-dispatch: a case is only created and moved by a named human `actor`.
"""
from __future__ import annotations

import os
import sqlite3
import threading
from datetime import datetime, timezone

from server.intel.text_norm import redact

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
        self.lock = threading.Lock()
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
    def list(self, dma_id: str | None = None) -> list[dict]:
        with self.lock:
            q, args = 'SELECT case_id FROM cases', ()
            if dma_id:
                q, args = q + ' WHERE dma_id=?', (dma_id,)
            ids = [r[0] for r in self.db.execute(q + ' ORDER BY case_id', args)]
            return [self._row(i) for i in ids]

    def get(self, case_id: str) -> dict | None:
        with self.lock:
            return self._row(case_id)

    def create(self, dma_id: str, owner: str, next_step: str, note: str = '') -> dict:
        with self.lock, self.db:
            n = self.db.execute('SELECT COUNT(*) FROM cases').fetchone()[0] + 1
            case_id = f'CASE-{n:04d}'
            self.db.execute('INSERT INTO cases(case_id, dma_id, owner, assigned_to, status, next_step) '
                            'VALUES (?,?,?,?,?,?)', (case_id, dma_id, owner, None, 'open', next_step))
            self._audit(case_id, owner, 'create', None, 'open', note)
        log_event('case_created', case_id=case_id, dma_id=dma_id, owner=owner)
        return self.get(case_id)

    def transition(self, case_id: str, to: str, actor: str, note: str = '', assigned_to: str | None = None) -> dict:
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
        return self.get(case_id)
