# CloudFlow 2.0 performance benchmarks

[Measured results](results/summary.md) · [Throughput chart](results/throughput.svg) · [Smart Fit chart](results/quality.svg) · [Run data](results/runs.csv) · [Per-job data](results/jobs.csv)

## Reproduction

Use Python 3.13, PostgreSQL 16 on loopback, Moto 5.1.22 and an isolated Python environment. Export commit 4627e1d outside the checkout with `git archive 4627e1d`. Install the exported backend requirements for the worker comparison and use the same environment for both versions. Install `moto[server]==5.1.22` and `psutil==7.2.2` for the harness. Use the current backend requirements for release tests and quality measurements. All queue and object operations are loopback-only and use fake SDK values.

```sh
python benchmarks/phase6/backlog.py --baseline /path/to/export \
  --database postgresql+psycopg://cloudflow@127.0.0.1:55432/postgres \
  --output benchmarks/phase6/results --large
python benchmarks/phase6/chart.py benchmarks/phase6/results/runs.csv benchmarks/phase6/results/throughput.svg
```

The database account must be able to create and drop test schemas. Every run has a new schema and emulator instance. The preload creates one deterministic 640 × 480 JPEG per job, with seed 4627, and places all messages in the queue before releasing workers. CPU and RSS are measured for worker processes. RSS is sampled every 50 ms and excludes PostgreSQL and the orchestrator. Moto RSS is recorded separately. Throughput includes worker startup and excludes preload. Backlog latency starts at worker release. Per-job processing latency starts at the recorded claim. Queue drain waits for the emulator's visible and in-flight counts to reach zero.

A separate pair under `results/release-worker-pair` uses `--pair-only --release-pythonpath /path/to/2.0/site-packages` to give the 2.0 worker its release dependencies while the benchmark driver and 1.0 worker keep the 1.0 environment. Use `--api-pair` in a separate output directory to compare native HTTP submission through completion. This sends two batches of five distinct files and keeps the normal quota, upload, queue and outbox paths in the measurement.

The primary comparison alternates version order and disables result caching by using legacy-shaped job rows. It measures backlog execution using equivalent dependencies and inputs. API uploads, the outbox publish path and production networking are outside that comparison. Local results combine native Windows processes with emulated S3 and SQS. Docker and production AWS have separate validation requirements.

Run one of `--scenario crash`, `--scenario duplicates`, `--scenario queue_outage`, `--scenario database_error`, or `--scenario cache` with a separate output directory. The crash scenario kills a worker after a real database claim, then measures elapsed time from the kill through completion with a three-second visibility lease. The outage scenario injects SQS client errors while leaving PostgreSQL and Moto S3 online. The cache scenario shares a cache identity for five equivalent inputs and compares the first encode with verified reuse.

For quality measurements, set `PYTHONPATH` to the backend folder and run `python benchmarks/phase6/quality.py benchmarks/phase6/results/quality.csv --photo /path/to/astronaut.png`. The optional photo is the [pinned scikit-image NASA fixture](https://github.com/scikit-image/scikit-image/blob/v0.25.2/skimage/data/astronaut.png). The script verifies its SHA-256. The other inputs are a deterministic gradient, a text graphic and high-entropy noise. SSIM is the mean over non-overlapping 8 × 8 grayscale windows against the decoded source. Ratios divide source PNG bytes by output bytes, so a ratio below one means expansion.

For browser timings, build the frontend and serve it on loopback. Install Playwright with Chromium in a temporary directory, set `PLAYWRIGHT_MODULE` to its installed module path when needed, and run `node benchmarks/phase6/frontend.cjs http://127.0.0.1:58081/ benchmarks/phase6/results/frontend.csv`. The script records sign-in route navigation and paint in fresh browser contexts. Desktop runs are unthrottled. The 390 px profile uses fourfold CPU throttling and a simulated 150 ms connection.

## Security and validation at benchmark time

| Area | Finding |
| --- | --- |
| Authentication | Argon2 password hashing and signed, expiring bearer tokens. Production now requires a secret of at least 32 bytes. Token verification requires both subject and expiry. The current release adds database-backed login and registration limits, a password work cap and local blocklist. |
| Authorization | Owner-scoped queries cover job lists, summary, details, retry, downloads and cache reuse. Administrator metrics require an explicit account UUID. Regression tests cover cross-user access and signed download issuance. |
| Uploads | Request, batch, decoded pixel and output bounds remain enforced. Pillow is restricted to JPEG, PNG and WebP while identifying untrusted uploads. Advanced encodes also have a subprocess deadline. |
| Quotas | Pending limits and rolling submission quotas are serialized per user in PostgreSQL. Retried jobs consume quota. Opening additional accounts bypasses per-user quotas, so public traffic needs ingress controls. |
| Signed downloads and cache | Private objects use short-lived URLs. The URL is a bearer capability until expiry. Cache reuse is scoped to user, source hash, normalized parameters and processing version. The processing version was bumped following the codec upgrade. |
| Secrets | Use environment variables and private configuration for secrets. Historical scans are point-in-time checks. |
| Cleanup | Dry-run is the default. Results are eligible only under an existing owner's job lock, after confirming the key is absent from references and differs from the recorded attempt. New originals under `uploads/v2/` are eligible after 24 hours only when cleanup holds the same owner-row lock as submission and the object has no job reference. Legacy originals and results without an owning job still need an offline inventory. |
| Migration | The PostgreSQL tests exercise fresh upgrade, prior data compatibility, downgrade and re-upgrade. A downgrade with shared Creator Studio inputs fails the restored uniqueness constraint and rolls back its DDL. |

Pillow, FastAPI, multipart parsing, PyJWT, pytest, Vite and the frontend source-map dependency were updated after dependency review. The final dependency scan is stored with the results. See the [Pillow release notes](https://github.com/python-pillow/Pillow/blob/main/docs/releasenotes/13.0.0.rst), [multipart advisory](https://github.com/Kludex/python-multipart/security/advisories/GHSA-pp6c-gr5w-3c5g), and [Vite advisory](https://github.com/advisories/GHSA-587h-7wmj-h5pm).

At the time of this benchmark, the Python environment passed 52 tests. The production frontend build and Chromium and WebKit journeys passed, including the seven viewport widths from 320 to 1440 px. Both Compose configurations validated. [pip-audit](results/python-audit-final.json) and [npm audit](results/npm-audit-final.json) returned zero known findings in the tested dependency sets at scan time.

## Durable local deployment

Moto is an in-memory development emulator. For persistence without AWS credentials, a candidate is PostgreSQL plus a disk-backed [SeaweedFS S3 gateway](https://github.com/seaweedfs/seaweedfs) and [ElasticMQ with on-disk H2 message storage](https://github.com/softwaremill/elasticmq#persisting-queues-and-messages-to-sql-database). The SDK can use test credentials. CloudFlow's shared emulator endpoint would need separate service URLs or a local proxy. The pair also needs volume, restart, signed-download and redrive tests. This evaluation used project documentation. The durable alternatives were not tested. The later local API scaling and source-resolution measurements used Docker Desktop.
