"""Structured JSON logs (one line per event). Free text must go through text_norm.redact before it gets here."""
import json
import logging
from datetime import datetime, timezone

log = logging.getLogger('nrw.api')


def log_event(event: str, **fields):
    rec = {'ts': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'event': event, **fields}
    log.info(json.dumps(rec, ensure_ascii=False, default=str))
