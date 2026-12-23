# CloudFlow 2.0

A scalable distributed image-processing and workflow automation platform developed by **Manish Mahato**.

**[Live Demo](https://35-154-47-31.sslip.io/)** · [API Documentation](docs/api.md)

CloudFlow lets users upload images, run processing jobs asynchronously, and retrieve results from a private workspace.

## Features

- Batch resize, compression, grayscale and JPEG/PNG conversion.
- Smart Fit for dimensions, crop or padding, format and target file size. Smart Compress offers quality and target-size modes.
- Creator Studio for up to four output presets per upload, and Workflow Builder for up to four sequential operations.
- Mobile-friendly file selection, individual progress, searchable and paginated history, retries, and short-lived signed downloads.
- Result caching within each account, account quotas and administrator-only operational metrics.

## System architecture

```mermaid
flowchart TB
  Browser["Web browser<br/>React image workspace"]

  subgraph EC2["AWS EC2 · t3.small"]
    direction TB
    TLS["Caddy<br/>HTTPS reverse proxy"]
    Nginx["Nginx<br/>React assets and API routing"]
    API["FastAPI · 1 replica<br/>JWT authentication and job API"]
    DB[("PostgreSQL 16<br/>Users, jobs, transactional outbox<br/>Leases and cache metadata")]
    Worker["Python worker · 1 replica<br/>Dispatch, Pillow processing<br/>Cache reuse and job recovery"]

    TLS -->|Loopback HTTP| Nginx
    Nginx <-->|API requests and responses| API
    API <-->|Auth, quotas, jobs and outbox| DB
    Worker <-->|Dispatch, claims, leases and results| DB
  end

  subgraph Managed["AWS managed services"]
    direction LR
    Queue["Amazon SQS<br/>Job notifications"]
    DLQ["Dead-letter queue"]
    Store[("Amazon S3<br/>Private originals and results")]
    Queue -->|Redrive| DLQ
  end

  Browser <-->|HTTPS, assets and API| TLS
  API -->|Upload originals| Store
  Worker <-->|Publish, poll, renew and acknowledge| Queue
  Worker <-->|Read, verify and write images| Store
  Browser -.->|Signed HTTPS download| Store
```

**Processing flow**

1. Caddy terminates HTTPS. Nginx serves the React application and forwards API requests to FastAPI, where JWT authentication, ownership checks and quotas are enforced.
2. FastAPI validates the upload, stores originals in private S3 and commits jobs and their outbox records together in PostgreSQL. The browser receives job IDs and polls the API for progress.
3. The worker publishes outbox notifications to SQS, then claims jobs in PostgreSQL with expiring leases. It renews message visibility during processing and can recover abandoned jobs directly from the database, even during a queue outage.
4. On a cache hit, the worker verifies and reuses a result owned by the same account. Otherwise, Pillow processes the original and the worker writes an attempt-specific S3 object. It commits the winning result before acknowledging the SQS message. Duplicate deliveries and bounded retries use the same job state.
5. FastAPI checks result ownership and issues a short-lived signed URL. The browser downloads the image directly from S3.

Cache keys combine account ownership, SHA-256, normalized operation parameters and processing version. JWT authentication, Argon2id password hashing, 8–128 character registration validation with a local SecLists blocklist, database-backed rate limits, private storage and least-privilege database roles protect the application.

**Stack:** Python 3.13, FastAPI, SQLAlchemy, Alembic, PostgreSQL 16, Pillow, React, TypeScript, Vite, Nginx, Caddy, Docker Compose, AWS EC2, S3 and SQS.

Production runs one API, one worker and PostgreSQL on the same EC2 instance, with the worker capped at 384 MiB. S3 and SQS are external managed services. Optional worker replicas and [API load balancing](docs/api-scaling.md) with round-robin or least-connections routing were evaluated locally. Production remains a single-host deployment.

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
