# Local deployment and worker operations

From the repository root, start the isolated development stack and open http://127.0.0.1:8080.

```sh
docker compose --env-file .env.example -f compose.dev.yml up --build --scale worker=2
```

Change the scale to 1, 2, or 4 using the same command. The local Compose file supplies fake SDK values and loopback endpoints for browser downloads. It uses no AWS account or credentials. Using the example env file explicitly keeps the local command independent of the checkout's AWS .env file. The stack starts PostgreSQL, Moto, a one-shot bucket and queue initializer, the API, and Nginx. The API applies migrations before the workers start.

Moto runs S3 and SQS in one Apache-2.0-licensed test server. It supports the SDK calls CloudFlow uses. Its queue and object state are ephemeral. Restarting workers is safe while PostgreSQL and Moto remain up. Recreating Moto loses its objects and queue, while PostgreSQL retains its rows. Use a fresh test project and data volume for a clean dataset after that reset.

SeaweedFS and ElasticMQ provide Apache-2.0 S3 and SQS alternatives as separate services. SeaweedFS adds disk-backed storage and ElasticMQ adds a separate JVM process. That combination is useful if storage must survive emulator restarts. LocalStack's current unified distribution requires an authentication token. Moto keeps the service count low for the current workflow. Resource comparisons between emulators were qualitative. Only Moto was measured in the local workflow.

- [Moto server documentation](https://docs.getmoto.org/en/latest/docs/server_mode.html) and [license](https://github.com/getmoto/moto/blob/master/LICENSE)
- [SeaweedFS](https://github.com/seaweedfs/seaweedfs) and [ElasticMQ](https://github.com/softwaremill/elasticmq)
- [LocalStack distribution and token requirements](https://blog.localstack.cloud/localstack-single-image-next-steps/)

## AWS configuration

The existing Compose and EC2 files keep the AWS SDK credential chain. Apply Alembic through the current revision before starting workers. Production uses WORKER_REPLICAS=1. The EC2 override caps the worker at 384 MiB and 0.75 CPU by default. Set MAX_IMAGE_PIXELS=12000000 for both API and worker on that host to match the conservative local image-size profile. The default without the setting remains 40 megapixels. Measure the host and process memory, job mix, CPU credits and queue backlog before raising replica or resource limits.

WORKER_POLL_SECONDS controls the SQS long poll between 1 and 20 seconds. WORKER_RECOVERY_SECONDS sets the minimum interval between empty PostgreSQL recovery scans. AWS defaults are 10 and 15 seconds. The local Compose stack uses LOCAL_WORKER_POLL_SECONDS and LOCAL_WORKER_RECOVERY_SECONDS with defaults of 2 and 3 seconds. A worker holds one processing attempt at a time. On termination it stops claiming more jobs and continues heartbeat and finalization for its current attempt. Compose allows two minutes to finish. Forced termination leaves lease recovery in charge.

## Metrics and cleanup

```sh
docker compose --env-file .env.example -f compose.dev.yml exec worker python -m worker.operations metrics
docker compose --env-file .env.example -f compose.dev.yml exec worker python -m worker.operations cleanup
```

Metrics report approximate SQS depth, database queue depth, outstanding dispatches, live replicas, active attempts, current failed jobs, retries on retained jobs and completed-job throughput and processing p95 over the last 15 minutes. Retry counts are derived from stored attempt counts. Metrics are snapshots and have no external collector.

Cleanup defaults to dry-run. The optional --apply flag deletes only attempt-specific results older than 24 hours whose owning job still exists and whose key is neither referenced nor owned by its recorded attempt. A row lock protects the check during deletion. Unreferenced new-format uploads are also eligible after 24 hours under the owner-row lock. Legacy objects and results without an owning job require an offline inventory. Review the dry-run before running cleanup against any persistent bucket.

## Preliminary local measurements

Each run submitted six concurrent four-image batches of the same 1024 × 1024 JPEG to the API using the compression operation. The input was 742,123 bytes. Each run completed 24 jobs. Independent native Windows worker processes used loopback Moto and PostgreSQL 16. Latency is job creation to completion. Throughput includes submission time. CPU is summed worker CPU time for the run and RSS is peak sampled aggregate worker resident memory.

| Workers | Jobs/s | p50 (s) | p95 (s) | Worker CPU (s) | Worker RSS (MiB) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 2.85 | 3.560 | 5.941 | 2.875 | 110.3 |
| 2 | 3.52 | 3.204 | 4.994 | 3.828 | 212.6 |
| 4 | 3.97 | 2.966 | 4.205 | 5.688 | 425.2 |

Peak sampled API and Moto RSS together was 240.0, 273.1, and 306.1 MiB, respectively. The memory figures exclude PostgreSQL and the load driver. Each replica count ran once. These measurements do not establish Docker or EC2 performance.
