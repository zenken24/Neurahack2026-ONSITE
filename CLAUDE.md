## Team
- A owns: server/ingest, server/intel, data/, docs/DATA_NOTE.md
- B owns: server/api, web/, deploy/, docs/LOADTEST.md
- Shared (tell partner first): docs/CONTRACT.md, server/models.py, docs/PLAN.md

## Stack (pre-approved; anything else needs asking)
Python 3.11, FastAPI, pydantic, pandas, numpy, scikit-learn, SQLite,
prometheus-client, pytest, locust | React + Vite + Leaflet | docker compose

## Done already — do not rewrite
- server/intel/reports.py, server/intel/text_norm.py (Role 3).
  Extend only with a new test in server/tests/.
- Reuse text_norm.redact() for any log line containing report text.

## Definition of done
- python -m pytest server/tests -q passes
- Never show high confidence on stale/missing data
- Never feed ground_truth_tag into ranking
- Roles use as_of from the scenario clock, never datetime.now()

## After finishing any task, unprompted
- append one line to docs/DECISIONS.md
- tick the R in docs/SPEC.md and the task in docs/PLAN.md §0 Status
- git pull --rebase && git commit -m "R<n>: <short>" && git push

## Never
- edit files outside your owner's folders
- change CONTRACT.md without a DECISIONS.md line
- refactor working code; edit Data_Pack/ originals
- commit anything under Neurahack2026-main/
