"""State handed to rank(state, as_of): the ingested tables + scenario feed status + roles switched off.

load_state()              base Data_Pack samples + generated history
apply_scenario(state, x)  scenario a..e bundle -> (new state, as_of). Replays are idempotent per call
                          (they never mutate the state passed in).
Scenario clocks are fixed instants in the 2025 data, never the wall clock.
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from ..ingest.history import PACK, load_all_metrics
from ..ingest.scenarios import apply_feed_status
from ..ingest.validate import ingest_csv, ingest_source
from .reports import load_pack

ROLES = ('temporal', 'hydraulic', 'reports', 'impact')
SCENARIO_CLOCK = {   # as_of used when a scenario is replayed
    'a': '2025-12-02T06:00:00Z',
    'b': '2025-12-01T17:18:00Z',
    'c': '2025-12-01T18:00:00Z',
    'd': '2025-12-03T06:00:00Z',
    'e': '2025-12-02T06:00:00Z',
}
BASE_CLOCK = '2025-12-01T18:00:00Z'


@dataclass
class State:
    metrics: pd.DataFrame
    reports: pd.DataFrame
    gazetteer: pd.DataFrame
    master: pd.DataFrame
    boundaries: dict
    work_orders: pd.DataFrame
    pressure_events: pd.DataFrame
    sites: pd.DataFrame
    crews: pd.DataFrame
    feed: dict = field(default_factory=dict)            # {dma_id: {feed_status, last_live_at}}
    disabled: set = field(default_factory=set)          # roles switched off via /admin/fail/{role}
    audit: list = field(default_factory=list)           # data-change events (e.g. work-order merges)
    rejected: list = field(default_factory=list)        # rows rejected at ingest

    def copy(self) -> 'State':
        return State(**{k: (v.copy() if isinstance(v, (pd.DataFrame, dict, set, list)) else v)
                                                      for k, v in self.__dict__.items()})


def load_state(pack: str | Path = PACK) -> State:
    pack = Path(pack)
    s = pack / 'samples'
    reports, gaz, master, geo = load_pack(str(pack))
    ids = set(master['dma_id'])
    m = load_all_metrics()
    wo = ingest_csv('work_orders', s / 'work_orders.csv', ids)
    pe = ingest_csv('pressure_events', s / 'pressure_events.csv', ids)
    crews = pd.read_csv(s / 'crews.csv')
    for c in ('shift_start', 'shift_end'):
        crews[c] = pd.to_datetime(crews[c], utc=True)
    return State(metrics=m['metrics'], reports=reports, gazetteer=gaz, master=master, boundaries=geo,
                 work_orders=wo['rows'], pressure_events=pe['rows'],
                 sites=pd.read_csv(s / 'critical_sites.csv'), crews=crews,
                 rejected=m['rejected'] + wo['rejected'] + pe['rejected'])


def merge_work_order_update(work_orders: pd.DataFrame, update: dict) -> tuple[pd.DataFrame, dict]:
    """Scenario E: merge by wo_id, PRESERVE the owner (assignee_role). Returns (table, audit entry)
    with the status change, closure time, resolution code and notes."""
    wo = work_orders.copy()
    i = wo.index[wo['wo_id'] == update['wo_id']]
    if len(i) != 1:
        raise KeyError(f'work order {update["wo_id"]!r} not found')
    i = i[0]
    before = wo.at[i, 'status']
    wo.at[i, 'status'] = update['status']
    wo.at[i, 'closed_at'] = pd.to_datetime(update.get('closed_at'), utc=True) if update.get('closed_at') else pd.NaT
    wo.at[i, 'resolution_code'] = update.get('resolution_code')
    wo.at[i, 'notes'] = update.get('notes')
    audit = {'ts': update.get('closed_at'), 'actor': 'system:work_order_update', 'action': 'work_order_merge',
             'wo_id': update['wo_id'], 'dma_id': wo.at[i, 'dma_id'], 'from': before, 'to': update['status'],
             'owner': wo.at[i, 'assignee_role'], 'resolution_code': update.get('resolution_code'),
             'note': update.get('notes')}
    return wo, audit


def _overlay(state: State, letter_dir: str, filename: str) -> None:
    p = PACK / 'scenarios' / letter_dir / filename
    r = ingest_csv('dma_metrics', p, set(state.master['dma_id']), partial=True)
    for c in ('metered_consumption_kl', 'night_flow_kl_h', 'inflow_kl'):
        r['rows'][c] = pd.to_numeric(r['rows'][c], errors='coerce').astype('float64')
    state.metrics = pd.concat([state.metrics, r['rows']], ignore_index=True).sort_values(['dma_id', 'ts']).reset_index(drop=True)
    state.rejected += r['rejected']


def apply_scenario(state: State, letter: str) -> tuple[State, str]:
    letter = letter.lower()
    if letter not in SCENARIO_CLOCK:
        raise ValueError(f'unknown scenario {letter!r}; expected a..e')
    st = state.copy()
    S = PACK / 'scenarios'
    if letter == 'a':
        _overlay(st, 'scenario_a_billing_spike', 'dma_metrics_overlay.csv')
    elif letter == 'b':
        extra = pd.read_csv(S / 'scenario_b_report_flood' / 'citizen_reports_burst.csv', dtype=str, keep_default_na=False)
        st.reports = pd.concat([st.reports, extra], ignore_index=True)
        _overlay(st, 'scenario_b_report_flood', 'dma_metrics_overlay.csv')
    elif letter == 'c':
        st.metrics, feed = apply_feed_status(st.metrics, S / 'scenario_c_stale_pressure' / 'pressure_feed_status.json')
        st.feed.update(feed)
    elif letter == 'd':
        _overlay(st, 'scenario_d_combined_stress', 'dma_metrics_overlay.csv')
    elif letter == 'e':
        upd = json.loads((S / 'scenario_e_case_closure' / 'work_order_update.json').read_text())
        st.work_orders, audit = merge_work_order_update(st.work_orders, upd)
        st.audit.append(audit)
        _overlay(st, 'scenario_e_case_closure', 'dma_metrics_normalize.csv')
    return st, SCENARIO_CLOCK[letter]
