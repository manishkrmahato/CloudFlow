# Optional API scaling

The local overlay uses the existing frontend Nginx as the same-origin API proxy. FastAPI replicas share PostgreSQL, the local signing secret, and the emulated object store and queue. A one-shot service runs Alembic before the replicas start. The worker remains a separate service and defaults to one replica. The production Compose files keep their existing single-API behavior.

## Start and scale locally

Run these commands from the repository root. The local UI listens on `127.0.0.1:8080`, and signed downloads use the loopback Moto port `4566`.

```sh
docker compose --env-file .env.example -f compose.dev.yml -f compose.api-scale.yml -p cloudflow-api-scale up -d --build --wait
docker compose --env-file .env.example -f compose.dev.yml -f compose.api-scale.yml -p cloudflow-api-scale up -d --no-deps --wait --scale api=4 api
python benchmarks/api_scaling.py api-scaling-runs.jsonl
python benchmarks/api_scaling_smoke.py
```

`API_REPLICAS` sets the default replica count. To switch from round-robin to least connections, set `API_BALANCE=least_conn` in the shell (`$env:API_BALANCE = 'least_conn'` in PowerShell), then run:

```sh
docker compose --env-file .env.example -f compose.dev.yml -f compose.api-scale.yml -p cloudflow-api-scale up -d --no-deps --wait --force-recreate frontend
```

This overlay uses the Nginx 1.28 line for upstream DNS resolution and reserves `172.29.248.10` for the proxy. If the subnet conflicts with a local network, change the subnet, proxy address, and trusted proxy address together. Keep the local service ports bound to loopback.

Docker DNS resolves the API service to its replica addresses. Nginx refreshes the upstream address set every three seconds and tracks failures in a shared zone. A connection error or applicable upstream failure can temporarily remove a peer for five seconds. Only GET, HEAD, and OPTIONS can fail over, with at most three total attempts inside a five-second retry window. A write can return an error if its selected replica disappears. After an ambiguous submission, check job history before submitting again. The proxy replaces client address headers, and the API trusts the fixed proxy address for rate limiting.

Docker sends Uvicorn SIGTERM directly. In-flight requests have up to 60 seconds to finish, within a 70-second container stop grace period. Compose does not provide an explicit per-replica drain before removing a replica from DNS. Expect a short convergence period when stopping or recreating a replica. Nginx is one process group on one host, and PostgreSQL connection pools and per-process password hashing slots grow with the replica count. This setup is for local testing. Moto stores state in memory.

## Measurements

The harness runs 1,500 authenticated job-summary requests per run with 16 concurrent clients and 100 warm-up requests. It rotates the order of the 1-, 2-, and 4-replica configurations over five repeats. It records successful requests per second, nearest-rank latency percentiles, status counts, and upstream distribution. The sampled CPU and memory figures sum the API containers only. Docker samples are coarse, so the memory values describe sampled peaks. The workload represents a small indexed read with JWT verification and shared PostgreSQL access. Upload and failure behavior are verified separately by the smoke script.

The round-robin runs used Docker Desktop 29.8.0 on Windows with an i5-12500H, 16 logical CPUs and 7.6 GiB visible to Docker. PostgreSQL 16, Moto and one worker shared the Docker host. Each latency column is the median of the five per-run percentiles. CPU is the median run average, with 100% representing one logical CPU. Memory is the largest observed aggregate sample across the five runs.

| API replicas | Successful requests/s, median (range) | P50 / P95 / P99 (ms) | API CPU | Peak API memory | Requests per replica per run |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 146.6 (128.7–161.8) | 103.9 / 156.7 / 181.6 | 130.9% | 95.7 MiB | 1,500 |
| 2 | 266.4 (259.0–269.8) | 48.3 / 127.3 / 143.4 | 225.5% | 180.5 MiB | 750 each |
| 4 | 428.9 (424.6–451.1) | 14.1 / 113.1 / 133.3 | 362.8% | 335.2 MiB | 375 each |

All 22,500 measured requests returned HTTP 200. Four replicas delivered 2.93 times the median throughput of one replica on this workload. These figures cover local authenticated reads. Upload throughput, least-connections throughput, and production instance capacity require separate measurements. [Raw runs](../benchmarks/api-scaling-runs.jsonl)

## Failure checks

Both routing modes passed six simultaneous authenticated uploads, owner isolation, processing and signed downloads. Both completed all 120 reads after a replica kill in the final smoke runs, including eight round-robin retries and four least-connections retries recorded by Nginx. Both also retried a refused connection with the failed peer still in DNS. A preliminary termination run returned brief HTTP 504 responses while Docker removed the replica from DNS. The local proxy can therefore experience a short interruption during a topology change.

Killing a replica while it held a submission request open returned HTTP 502. Nginx logged a single upstream attempt and the account gained no job. Sending SIGTERM while another upload waited on a PostgreSQL row lock let the request finish with HTTP 202 and one completed job. After restarting the stopped replica, the same token worked on both replicas without restarting Nginx.
