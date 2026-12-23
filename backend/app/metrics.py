import logging

from sqlalchemy import text

from .aws import sqs
from .config import settings

logger = logging.getLogger("cloudflow.metrics")


def operational_metrics(db):
    report = dict(db.execute(text("""
        SELECT count(*) FILTER (WHERE status = 'QUEUED') AS queued_jobs,
               count(*) FILTER (WHERE status = 'PROCESSING' AND lease_expires_at > now()) AS active_attempts,
               count(*) FILTER (WHERE status = 'FAILED') AS failed_jobs,
               coalesce(sum(greatest(attempt_count - 1, 0)), 0) AS retries_on_retained_jobs,
               (SELECT count(*) FROM job_dispatch) AS pending_dispatches,
               (SELECT count(*) FROM worker_presence WHERE expires_at > now()) AS active_workers
        FROM jobs
    """)).mappings().one())
    report.update(db.execute(text("""
        SELECT count(*) AS completions_15m,
               count(*) FILTER (WHERE cache_hit) AS cache_hits_15m,
               count(*) / 15.0 AS jobs_per_minute_15m,
               percentile_cont(0.95) WITHIN GROUP (
                   ORDER BY extract(epoch FROM completed_at - started_at)
               ) FILTER (WHERE NOT cache_hit) AS processing_p95_seconds_15m
        FROM jobs WHERE status = 'COMPLETED' AND completed_at >= now() - interval '15 minutes'
    """)).mappings().one())
    try:
        report["sqs_approximate"] = sqs().get_queue_attributes(
            QueueUrl=settings.aws_sqs_queue_url,
            AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"],
        )["Attributes"]
    except Exception:
        logger.exception("SQS queue depth unavailable")
        report["sqs_approximate"] = None
    return report
