# CloudFlow 2.0

A distributed image-processing application by **Manish Mahato**, built as a software engineering portfolio project.

**[Live demo](https://35-154-47-31.sslip.io/)** · [Legacy demo (307 redirect)](https://cloud-flow-virid.vercel.app/) · [API reference](docs/api.md)

CloudFlow lets users upload images, run processing jobs asynchronously, and retrieve results from a private workspace.

## Features

- Batch resize, compression, grayscale and JPEG/PNG conversion.
- Smart Fit for dimensions, crop or padding, format and target file size. Smart Compress offers quality and target-size modes.
- Creator Studio for up to four output presets per upload, and Workflow Builder for up to four sequential operations.
- Mobile-friendly file selection, individual progress, searchable and paginated history, retries, and short-lived signed downloads.
- Result caching within each account, account quotas and administrator-only operational metrics.

## Architecture

```mermaid
flowchart LR
  Browser --> Proxy["Caddy / Nginx"]
  Proxy --> UI["React"]
  Proxy --> API["FastAPI"]
  API --> DB["PostgreSQL"]
  API --> Store["Private S3"]
  Worker["Independent workers"] --> DB
  Worker --> Queue["SQS / DLQ"]
  Worker --> Store
```

Job creation and outbox insertion commit together in PostgreSQL. Independent workers dispatch notifications, claim jobs atomically with expiring leases, renew visibility, and publish to attempt-specific object keys. The database selects the winning result before message acknowledgement. Duplicate delivery and abandoned attempts are handled through idempotent transitions and bounded retries. Recovery scans allow work to continue during queue outages.

Cache keys combine account ownership, SHA-256, normalized operation parameters and processing version. JWT authentication, Argon2id password hashing, 8–128 character registration validation with a local SecLists blocklist, database-backed rate limits, private storage and least-privilege database roles protect the application.

**Stack:** Python 3.13, FastAPI, SQLAlchemy, Alembic, PostgreSQL 16, Pillow, React, TypeScript, Vite, Nginx, Caddy, Docker Compose, AWS EC2, S3 and SQS.

Production runs one API and one worker on an EC2 t3.small, with the worker capped at 384 MiB. Optional local worker replicas and [API load balancing](docs/api-scaling.md) support round-robin and least-connections routing.

## Run locally

Install Docker with Compose v2. No AWS account or credentials are required for the disposable local stack.

```sh
git clone https://github.com/manishkrmahato/CloudFlow.git
cd CloudFlow
docker compose --env-file .env.example -f compose.dev.yml up --build --scale worker=1
```

Open [localhost:8080](http://localhost:8080), register, and upload an image. PostgreSQL migrations and local object/queue initialization run automatically. Stop with `docker compose --env-file .env.example -f compose.dev.yml down`. The PostgreSQL volume persists, while Moto's emulated storage and queues are disposable.

For independent workers, change the scale to 2 or 4. See [local setup and operations](docs/local-workers.md) and [deployment and migration](docs/deployment.md).

## Verified local benchmarks

| Workload | Result |
| --- | --- |
| Five 100-job runs per version, one worker, equivalent dependencies | Median throughput 0.60 → 5.26 jobs/s (8.71× using unrounded values); median run p95 161.03 → 18.19 s (88.7% lower). All 1,000 jobs completed. |
| One 1,000-job run, four workers | 1,000 completed at 8.88 jobs/s; peak sampled aggregate worker RSS 415.2 MiB. |
| Five runs per API replica count, 1,500 authenticated reads per run | Median throughput 146.6, 266.4 and 428.9 requests/s with 1, 2 and 4 replicas. All 22,500 requests returned HTTP 200. |
| Five equivalent cached jobs, one local run | Four cache hits; cold processing 0.679 s, median cached processing 0.034 s. |

The worker comparison uses native Windows processes, loopback PostgreSQL and Moto against the original commit `4627e1d`. API scaling uses Docker Desktop, PostgreSQL and Moto. These are controlled local results. They exclude production AWS networking and establish no production throughput guarantee.

[Methodology, raw data and reproduction](benchmarks/phase6/README.md) · [API scaling measurements](docs/api-scaling.md) · [Resolution benchmarks](docs/source-resolution.md)

## Verification

The CI workflow runs Python tests and the frontend build. For local Python testing, install `backend/requirements.txt`, set `PYTHONPATH` to the backend directory, `DATABASE_URL=sqlite://`, `JWT_SECRET=local-test-only`, `AWS_EC2_METADATA_DISABLED=true`, and `AWS_ENDPOINT_URL=http://127.0.0.1:1`. Run `python -m pytest backend/tests worker/tests` from the root. Set `CLOUDFLOW_TEST_POSTGRES_URL` to an isolated PostgreSQL database to include concurrency and migration tests. In `frontend/`, run `npm ci` and `npm run build`.

## Limitations

- Up to five images, 10 MiB each and 12 MiB combined per batch. Advanced processing has a 35-second subprocess deadline and bounded encoding attempts.
- Smart Fit Contain supports eligible baseline JPEG input up to 24 MP through early downsampling. Most advanced tools retain an 8 MP limit. Supported source limits depend on operation and format.
- Tight file-size targets can fail within the selected format, dimensions and quality bounds. The optimizer reports misses explicitly.
- One EC2 host is the production failure domain. Local Moto does not provide durable object or queue storage. Migration to a different provider requires a validated database restore, object copy and queue compatibility checks.

[Architecture](docs/architecture.md) · [Secure deployment](docs/deployment.md) · [Third-party password corpus license](backend/app/common-passwords.LICENSE.txt)
