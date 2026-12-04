"""Pydantic shapes for the HTTP API. Mirrors docs/CONTRACT.md exactly; change both together (DECISIONS.md line)."""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

CaseStatus = Literal['open', 'assigned', 'acknowledged', 'in_progress', 'escalated', 'resolved', 'closed']


class Evidence(BaseModel):
    field: str
    value: Any = None
    baseline: Any = None
    source_ts: Optional[str] = None


class RoleOutput(BaseModel):
    role: str
    dma_id: str
    score: float = Field(ge=0, le=1)
    confidence: float = Field(ge=0, le=1)
    evidence: list[Evidence] = []
    status: Literal['ok', 'degraded', 'down'] = 'ok'
    flags: list[str] = []
    version: str


class Pattern(BaseModel):
    type: str
    evidence: list[Evidence] = []


class RoleScores(BaseModel):
    temporal: Optional[float] = None
    hydraulic: Optional[float] = None
    reports: Optional[float] = None
    impact: Optional[float] = None


class CriticalSite(BaseModel):
    site_id: str
    name: str
    site_type: str
    distance_m: Optional[float] = None


class Impact(BaseModel):
    nrw_band_kl_day: list[float] = []
    critical_sites_400m: list[CriticalSite] = []


class Freshness(BaseModel):
    pressure_status: Literal['live', 'stale', 'offline']
    last_live_at: Optional[str] = None


class QueueItem(BaseModel):
    model_config = ConfigDict(extra='allow')    # A's additive fields (e.g. explanation) pass through
    rank: int
    dma_id: str
    score: float = Field(ge=0, le=1)
    confidence: float = Field(ge=0, le=1)
    review_required: bool
    patterns: list[Pattern] = []
    role_scores: RoleScores
    roles_missing: list[str] = []
    factors: dict[str, Any] = {}
    impact: Impact
    next_step: str
    caveats: list[str] = []
    freshness: Freshness
    rank_frozen_at: Optional[str] = None
    model_version: str
    policy_version: str
    alert_bn: str = ''


class AuditEntry(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    ts: str
    actor: str
    action: str
    from_: Optional[str] = Field(default=None, alias='from')
    to: Optional[str] = None
    note: str = ''


class Case(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    case_id: str
    dma_id: str
    owner: str
    assigned_to: Optional[str] = None
    status: CaseStatus
    next_step: str = ''
    audit: list[AuditEntry] = []


class CaseCreate(BaseModel):
    dma_id: str = Field(pattern=r'^DMA-[A-Z]{3}-[0-9]{3}$')
    owner: str = Field(min_length=1, max_length=80)
    next_step: Optional[str] = Field(default=None, max_length=500)   # defaults to the queue item's next_step
    note: str = Field(default='', max_length=1000)


class TransitionIn(BaseModel):
    to: CaseStatus
    actor: str = Field(min_length=1, max_length=80)          # always a human: no auto-dispatch
    note: str = Field(default='', max_length=1000)
    assigned_to: Optional[str] = Field(default=None, max_length=80)
