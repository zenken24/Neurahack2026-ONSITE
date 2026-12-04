"""T15 load test: the prioritization API (GET /queue), PLAN section 5.

Headless, one run per concurrency level (see deploy/loadtest.sh):
  locust -f deploy/locustfile.py --headless -u 25 -r 25 -t 60s --host http://localhost:8000 --csv out/u25

A request only counts as a success if the status is 200 AND the body is a non-empty, correctly ranked
queue whose items carry model/policy versions (so a fast but wrong/empty answer is an error).
"""
from locust import HttpUser, between, task


class Operator(HttpUser):
    # A control-room screen polls the queue; 0.5-1.5 s think time is far more aggressive than the UI's 15 s refresh.
    wait_time = between(0.5, 1.5)

    @task
    def queue(self):
        with self.client.get('/queue', name='GET /queue', catch_response=True) as r:
            if r.status_code != 200:
                r.failure(f'status {r.status_code}')
                return
            try:
                q = r.json()
            except ValueError:
                r.failure('body is not JSON')
                return
            if not q:
                r.failure('empty queue')
            elif [i['rank'] for i in q] != list(range(1, len(q) + 1)):
                r.failure('ranks not 1..n')
            elif not all(i.get('model_version') and i.get('policy_version') for i in q):
                r.failure('missing model/policy version')
            elif r.headers.get('X-Queue-Source') != 'intel':
                r.failure(f"degraded source {r.headers.get('X-Queue-Source')}")
            else:
                r.success()
