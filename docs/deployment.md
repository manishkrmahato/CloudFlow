# Deployment and portability

CloudFlow runs on EC2 with one API and one worker. Caddy terminates public HTTPS, Nginx serves React and proxies API requests, and PostgreSQL stores accounts, job metadata and the dispatch outbox. Keep the database, API and frontend listener private. Only HTTPS and the required certificate-validation traffic should be public.

## Configuration

Use `.env.example` as a template. Store real values outside Git. Set strong database and JWT secrets, a private S3 bucket, the SQS queue URL, the AWS region, the public origin and the trusted proxy addresses. Use an EC2 instance role for AWS credentials. The [policy templates](iam-policy.json) illustrate required object and queue operations. Keep S3 public access blocked and encryption enabled, configure an SQS dead-letter queue, and align its visibility timeout with the worker lease.

Use the Compose base, EC2 override and [release overlay](../compose.release.ec2.yml). Build Linux images off-host and set the image tags for the release. Run Alembic once with a migration identity before starting API or worker processes. Runtime database credentials must use a restricted account. The [runtime grants example](ingress/runtime-grants.sql.example) grants only the application's required access. The production API starts Uvicorn directly, and the frontend waits for API health.

The [ingress examples](ingress/README.md) describe secure forwarding. Verify the actual Docker gateway and proxy peer addresses before configuring trust. Retain one API and one worker by default. The worker has a 384 MiB memory cap and 0.75 CPU limit.

## Release and recovery

1. Save the current image identifiers and proxy configuration. Take an encrypted off-host PostgreSQL backup and verify a restore to isolated PostgreSQL 16. Preserve object keys and queue configuration.
2. Pause submissions, drain jobs, and check the outbox. Apply migrations with the migration role before deploying compatible images. Start the API, wait for readiness, then start dependent services.
3. Verify TLS, authentication, uploads, processing, downloads, historical data and queue recovery. Observe memory, swap, CPU, OOM events and errors before restoring full traffic.
4. Preserve rollback images. Restore previous images only when the database and pending jobs are compatible. Older workers cannot process newly accepted high-resolution JPEG jobs. Drain or inventory them before rollback. A schema downgrade requires a separate compatibility review.

## Moving away from AWS

Check plan and credit expiration early. Select a host, PostgreSQL 16 and durable private S3-compatible object storage. Validate signed URLs, checksum and download behavior. Select an SQS-compatible queue only after testing visibility renewal, redelivery and dead-letter handling. Moto is a disposable test emulator.

Pause submissions and drain workers. Export PostgreSQL and copy originals and outputs under their existing keys. Restore and compare migration revisions, counts and object references. Reconcile the outbox against the new queue, and avoid simultaneous dispatchers targeting different endpoints.

Configure database, object and queue endpoints, allowed origins and trusted proxies. Preserve JWT key custody or deliberately reset browser sessions. Test the new HTTPS origin before updating the [legacy entry point](public-entrypoint.md). Retain the previous data and backup until acceptance.
