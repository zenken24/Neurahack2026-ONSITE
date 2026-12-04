# deploy/: operator runbook (platform, B)

Every command below was run on the demo laptop during the freeze. Start from the repo root.

## Start
```bash
docker compose -f deploy/docker-compose.yml up --build -d                                # api :8000 + web :5173
docker compose -f deploy/docker-compose.yml --profile observability up --build -d        # + Prometheus :9090
curl -s localhost:8000/health                                                            # "status": "ok", "queue_source": "intel"
```
The fresh-clone, no-cache build becomes healthy in about 60 s. Base images are pulled the first time.

## Before the live demo: start clean
A scenario reset does not delete cases, so rehearsal cases stay in the `nrw-data` volume. Drop the volume:
```bash
docker compose -f deploy/docker-compose.yml down -v && docker compose -f deploy/docker-compose.yml up -d
curl -s localhost:8000/cases            # []
```

## Rehearse (checks every number in docs/DEMO.md, through the UI's /api proxy)
```bash
python3 deploy/rehearse.py http://localhost:5173 2      # exit 0 = ALL CHECKS PASSED; leaves cases behind, so start clean afterwards
```

## Failure switches (the UI "Demo controls" panel calls the same endpoints)
| Switch | Effect | Recover |
|---|---|---|
| `POST /admin/fail/temporal` (or `hydraulic`, `reports`, `impact`) | fuses the remaining roles, shows `roles_missing`, `review_required` | `?on=false` |
| `POST /admin/fail/model` | serves the last good ranking, `X-Queue-Source: snapshot`, every item needs review, health `degraded` | `?on=false` |
| `POST /admin/fail/db` | cases are read-only from the cache; writes return 503; the queue is still served | `?on=false` |
| `GET /admin/fail` | current switch state | |

If `ADMIN_TOKEN` is set in the shell before `up`, send it as the `X-Admin-Token` header.

## Evidence generators
```bash
python3 deploy/resilience_demo.py http://localhost:8000 > docs/RESILIENCE.md     # standard library only
pip install -r deploy/requirements-loadtest.txt && bash deploy/loadtest.sh http://localhost:8000 60s   # -> docs/loadtest/, see docs/LOADTEST.md
```

## Without Docker
```bash
NRW_DB_PATH=var/nrw.db uvicorn server.api.main:app --port 8000
cd web && npm install && npm run dev            # :5173; API_TARGET=http://host:port changes the proxy target
```
This path was verified with `rehearse.py`: all checks passed.

## Where to look when something is wrong
- `docker compose -f deploy/docker-compose.yml logs -f api` shows one JSON line per event (ingest rejects, replays, case transitions, fail toggles).
- `GET /health` reports each component: roles, queue_source, last_good_rank_at, db, and pressure_feeds_not_live.
- Response headers `X-Queue-Source`, `X-As-Of`, `X-Model-Version` and `X-Policy-Version` are on every response.
- The UI shows a red banner when the queue source is not `intel`, and a yellow banner when roles are missing or the DB is read-only.
