# CloudFlow 2.0 architecture

FastAPI validates uploads and stores originals in private S3. It writes job and outbox rows in one PostgreSQL transaction. A worker publishes queue notifications from the outbox. SQS wakes workers, and PostgreSQL tracks the authoritative job state and pending work.

Each worker claims one job using a row lock, an attempt UUID and an expiring lease. The worker checks the lease for publication, writes to a key unique to that attempt, commits the winning output pointer, then acknowledges the message. Database recovery scans reclaim abandoned work and continue during a queue outage. Retries are bounded and duplicate notifications are expected.

The browser polls for visible work, filters job history and requests short-lived signed URLs. Cache reuse is scoped to an account and processing version. Account quotas protect job admission. Authentication has separate database-backed login and registration limits and two concurrent password operations per API process.

The local stack runs PostgreSQL and Moto. PostgreSQL state persists in the Compose volume. Moto state is disposable. Production uses EC2, PostgreSQL, S3 and SQS. See the [deployment guide](deployment.md) for backups, recovery and migration.
