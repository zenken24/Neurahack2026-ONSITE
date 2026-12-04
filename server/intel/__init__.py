"""Intelligence package (owner A).

    from server import intel
    q = intel.rank(state, as_of)                      # list[QueueItem dict] per docs/CONTRACT.md

`state` is normally an `intel.State` (see load_state / apply_scenario). For the platform (B), whose own
state object is not a State, rank() accepts any object: it uses `state.intel_state` if present, else a cached
base State, and honours `state.disabled` / `state.failed_roles` (the /admin/fail switches).
"""
from __future__ import annotations

_BASE = None


def _engine(obj):
    from .state import State, load_state
    global _BASE
    if isinstance(obj, State):
        return obj
    st = getattr(obj, 'intel_state', None)
    if not isinstance(st, State):
        if _BASE is None:
            _BASE = load_state()
        st = _BASE
    extra = [p for p in (getattr(obj, 'extra_reports', None) or []) if isinstance(p, str)]
    if extra:                                                # e.g. the Scenario B burst the platform has loaded
        import pandas as pd
        have = {tuple(r) for r in st.reports[['report_id']].itertuples(index=False)}
        add = pd.concat([pd.read_csv(p, dtype=str, keep_default_na=False) for p in extra], ignore_index=True)
        add = add[[(r,) not in have for r in add['report_id']]]
        if len(add):
            st = st.copy()
            st.reports = pd.concat([st.reports, add], ignore_index=True)
    off = set(getattr(obj, 'disabled', None) or getattr(obj, 'failed_roles', None) or ())
    if off != st.disabled:
        st = st.copy()
        st.disabled = off
    return st


def rank(state, as_of):
    from .ranker import rank as _rank
    return _rank(_engine(state), as_of)


def rank_detail(state, as_of):
    from .ranker import rank_detail as _rd
    return _rd(_engine(state), as_of)


def load_state(*a, **k):
    from .state import load_state as _l
    return _l(*a, **k)


def apply_scenario(state, letter):
    from .state import apply_scenario as _a
    return _a(state, letter)
