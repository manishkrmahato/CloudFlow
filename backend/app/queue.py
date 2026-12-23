import logging
from datetime import timedelta

from sqlalchemy import func, select

from .config import settings
from .database import SessionLocal
from .models import JobDispatch

logger = logging.getLogger("cloudflow.dispatch")


def publish_job(queue) -> bool:
    with SessionLocal.begin() as db:
        row = db.scalar(select(JobDispatch).where(
            JobDispatch.available_at <= func.clock_timestamp(),
        ).order_by(JobDispatch.available_at, JobDispatch.job_id).limit(1).with_for_update(skip_locked=True))
        if row is None:
            return False

        try:
            queue.send_message(QueueUrl=settings.aws_sqs_queue_url, MessageBody=str(row.job_id))
        except Exception:
            logger.exception("Dispatch failed for job %s", row.job_id)
            row.failures += 1
            delay = timedelta(seconds=min(60, 2 ** min(row.failures, 6)))
            row.available_at = func.clock_timestamp() + delay
        else:
            db.delete(row)
        return True
