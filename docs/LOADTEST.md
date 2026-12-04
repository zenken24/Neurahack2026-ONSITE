# LOADTEST.md: Load test of the prioritization API (T15)

**Path tested:** `GET /queue`, the ranked-queue (prioritization) API that the operator UI polls.
**Result:** 5,015 requests over 3 × 60 s at 10, 25 and 50 concurrent users. **0 errors.** Median latency 6–8 ms. p95 was 240 ms at 10 users, 51 ms at 25 and 21 ms at 50. The tail comes from a few isolated stalls (see below), not from load.

## Method

| Item | Value |
|---|---|
| Target | the `docker compose` stack (`deploy/docker-compose.yml`), API container on `http://localhost:8000` |
| Server | 1 uvicorn worker, Python 3.11, FastAPI. The queue is A's `intel.rank_detail`, cached and recomputed only on replay, ingest or toggles |
| State | baseline Data_Pack + 28-day generated history, scenario clock `2025-12-01T18:00:00Z`, `X-Queue-Source: intel` |
| Load generator | locust 2.48, headless, on the same laptop (`deploy/locustfile.py`) |
| Users | 10, 25, 50; all spawned at once; each run 60 s; think time 0.5–1.5 s per user (much faster than the UI's 15 s refresh) |
| Error rule | a request fails if it is not HTTP 200, **or** the body is not a non-empty JSON queue with ranks 1..n, model/policy versions on every item, and `X-Queue-Source: intel`. A fast but degraded answer counts as an error |
| Hardware | Apple M1, 8 cores; Docker Desktop VM with 8 CPUs, 3.8 GiB |
| Command | `bash deploy/loadtest.sh http://localhost:8000 60s` (needs `pip install -r deploy/requirements-loadtest.txt`) |
| Raw data | `docs/loadtest/u{10,25,50}_stats.csv`, `_stats_history.csv` (per second), `_failures.csv`, `server_metrics_after.txt` |

## Results (client side, locust; milliseconds)

| Users | Requests | Errors | Error % | Req/s | p50 | p90 | p95 | p98 | p99 | max | mean |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 573 | 0 | 0.0 % | 9.6 | 8 | 46 | 240 | 570 | 2,300 | 2,525 | 68.4 |
| 25 | 1,462 | 0 | 0.0 % | 24.5 | 7 | 16 | 51 | 130 | 630 | 1,094 | 23.5 |
| 50 | 2,980 | 0 | 0.0 % | 49.8 | 6 | 12 | 21 | 81 | 110 | 582 | 12.2 |

Response size: 26.7 kB (8 queue items with evidence, factors and explanation).

**Server side** (`/metrics`, `nrw_http_request_duration_seconds{route="/queue"}`): 5,082 requests (the 5,015 above plus smoke checks), 48.1 s total, so a **9.5 ms mean inside the API**. The client-side mean over the three runs is 21.9 ms.

## Reading the numbers

- **Throughput equals the offered load.** Requests per second ≈ users / mean think time at every level, so the API was not saturated at 50 users. 50 users polling once a second is far more than one control room needs.
- **Latency does not grow with load.** p50 stays at 6–8 ms, and p90 and p95 go *down* from 10 to 50 users.
- **The tail comes from stalls at a few moments, not from load.** The per-second history shows the slow requests clustered rather than spread out:
  - 10 users (the first run on a freshly started stack): about 5 % of requests took over 240 ms. The first seconds were slow (p50 140 ms at t = 1 s, back to single-digit ms afterwards), and the maximum of 2.5 s came at t ≈ 50 s. This looks like warm-up plus one stall.
  - 25 users: a jump to 1.1 s around t ≈ 7 s.
  - 50 users: a jump to 0.58 s around t ≈ 20 s; 95 % of requests finished within 21 ms.
  - Because the server-side mean (9.5 ms) is less than half the client-side mean (21.9 ms), part of this delay happens outside the handler.
  - Likely contributors are Docker Desktop's port forwarding, its VM, and locust sharing the same laptop. **We have not proven the cause.**
- The rank computation itself is not on the request path: `nrw_rank_duration_seconds` is about 50–80 ms, and it runs only when the data or a toggle changes.

## Limitations

- One machine runs both the load generator and the system under test, through Docker Desktop's VM. Numbers on a Linux host or separate machines will differ, most likely in the tail.
- Only `GET /queue` was load-tested, which is the path the spec asks for ("one meaningful path"). Writes (cases, ingest) were not load-tested; SQLite serialises writes.
- One uvicorn worker. If needed, `--workers N` would scale reads, but each worker then has its own cached ranking and case DB connection.
- 60 s runs show steady-state behaviour, not long-run stability, memory growth or soak behaviour.
