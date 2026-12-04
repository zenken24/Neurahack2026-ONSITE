"""Observability (T12): Prometheus metrics + JSON log formatting for every logger (api, ingest, intel, uvicorn)."""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

REGISTRY = CollectorRegistry()

HTTP_REQUESTS = Counter('nrw_http_requests_total', 'HTTP requests', ['method', 'route', 'status'], registry=REGISTRY)
HTTP_LATENCY = Histogram('nrw_http_request_duration_seconds', 'HTTP latency', ['method', 'route'], registry=REGISTRY,
                         buckets=(.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5))
RANK_SECONDS = Histogram('nrw_rank_duration_seconds', 'intel.rank_detail duration', registry=REGISTRY,
                         buckets=(.01, .025, .05, .1, .25, .5, 1, 2.5))
RANK_FAILURES = Counter('nrw_rank_failures_total', 'rank() failures (fallback served)', registry=REGISTRY)
QUEUE_ITEMS = Gauge('nrw_queue_items', 'items in the served queue', registry=REGISTRY)
QUEUE_REVIEW = Gauge('nrw_queue_review_required', 'queue items flagged review_required', registry=REGISTRY)
QUEUE_SOURCE = Gauge('nrw_queue_source', 'where the served queue comes from (1 = active)', ['source'], registry=REGISTRY)
ROLE_UP = Gauge('nrw_role_up', '1 if the intelligence role is up', ['role'], registry=REGISTRY)
DB_UP = Gauge('nrw_db_up', '1 if the case DB is reachable', registry=REGISTRY)
FEED_NOT_LIVE = Gauge('nrw_pressure_feeds_not_live', 'DMAs whose pressure feed is stale/offline', registry=REGISTRY)
FUSION_RULES = Counter('nrw_fusion_rules_fired_total', 'fusion rules fired per ranking', ['rule'], registry=REGISTRY)
INGEST_ROWS = Counter('nrw_ingest_rows_total', 'ingested rows', ['source', 'result'], registry=REGISTRY)
SCENARIO_REPLAYS = Counter('nrw_scenario_replays_total', 'scenario replays', ['scenario'], registry=REGISTRY)
CASE_EVENTS = Counter('nrw_case_events_total', 'case create/transition events', ['action'], registry=REGISTRY)
ADMIN_FAILS = Counter('nrw_admin_fail_toggles_total', 'resilience toggles', ['target', 'state'], registry=REGISTRY)


class JsonFormatter(logging.Formatter):
    """One JSON object per line. Messages that already are JSON (fusion/case events) are embedded, not escaped."""

    def format(self, record):
        msg = record.getMessage()
        rec = {'ts': datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec='milliseconds'),
               'level': record.levelname, 'logger': record.name}
        try:
            parsed = json.loads(msg) if msg.startswith('{') else None
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            rec.update({k: v for k, v in parsed.items() if k != 'ts'})
        else:
            rec['msg'] = msg
        if record.exc_info:
            rec['exc'] = self.formatException(record.exc_info)
        return json.dumps(rec, ensure_ascii=False, default=str)


def setup_logging():
    h = logging.StreamHandler()
    h.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [h]
    root.setLevel(os.environ.get('LOG_LEVEL', 'INFO'))
    for name in ('uvicorn', 'uvicorn.access', 'uvicorn.error'):
        lg = logging.getLogger(name)
        lg.handlers[:] = []
        lg.propagate = True
    logging.getLogger('httpx').setLevel(logging.WARNING)
