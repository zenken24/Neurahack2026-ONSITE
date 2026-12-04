"""Structured event logs (one JSON line per event, formatted by obs.JsonFormatter).
Free text must go through text_norm.redact before it gets here."""
import json
import logging

log = logging.getLogger('nrw.api')


def log_event(event: str, **fields):
    log.info(json.dumps({'event': event, **fields}, ensure_ascii=False, default=str))
