import io
import json
import logging
import signal
import subprocess
import sys
import time
from datetime import timedelta
from threading import Event, Thread
from uuid import UUID, uuid4

from botocore.exceptions import ClientError
from sqlalchemy import func, or_, select, update

from app.aws import s3, sqs, s3_transfer_config
from app.config import settings
from app.database import SessionLocal
from app.models import Job, JobStatus
from app.operations import InvalidImage, process_image
from app.product_processing import PROCESSING_VERSION, encoded_metadata
from app.product_specs import ADVANCED
from app.queue import publish_job
from worker.operations import report_presence


logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("cloudflow.worker")

MAX_ATTEMPTS = 4
MAX_ATTEMPT_SECONDS = 900


def claim(job_id: UUID | None = None) -> Job | None:
    with SessionLocal.begin() as db:
        now = func.clock_timestamp()
        query = select(Job).where(or_(
            (Job.status == JobStatus.QUEUED) & or_(Job.retry_at.is_(None), Job.retry_at <= now),
            (Job.status == JobStatus.PROCESSING) & or_(
                Job.lease_expires_at.is_(None), Job.lease_expires_at <= now,
            ),
        ))
        if job_id is not None:
            query = query.where(Job.id == job_id)
        job = db.scalar(query.order_by(Job.created_at, Job.id).limit(1).with_for_update(skip_locked=True))
        if job is None:
            return None

        if job.run_attempt_count >= MAX_ATTEMPTS:
            job.status = JobStatus.FAILED
            job.error_message = "Processing attempts exhausted. You can retry this job."
            job.attempt_id = job.lease_expires_at = job.retry_at = None
            return None

        started_at = db.scalar(select(now))
        if job.cache_key and job.cache_key.startswith(f"{PROCESSING_VERSION}:"):
            digest = job.cache_key.split(":", 1)[1]
            lock_key = int.from_bytes(bytes.fromhex(digest[:16]), signed=True)
            acquired = db.scalar(select(func.pg_try_advisory_xact_lock(lock_key)))
            if not acquired or db.scalar(select(Job.id).where(
                Job.id != job.id, Job.user_id == job.user_id, Job.cache_key == job.cache_key,
                Job.status == JobStatus.PROCESSING, Job.lease_expires_at > now,
            ).limit(1)):
                job.status = JobStatus.QUEUED
                job.attempt_id = job.lease_expires_at = None
                job.retry_at = started_at + timedelta(seconds=2)
                return None
        job.status = JobStatus.PROCESSING
        job.attempt_id = uuid4()
        job.run_attempt_count += 1
        job.attempt_count += 1
        job.started_at = started_at
        job.lease_expires_at = started_at + timedelta(seconds=settings.aws_sqs_visibility_timeout)
        job.retry_at = job.error_message = None
        return job


def update_attempt(job: Job, **values) -> bool:
    with SessionLocal.begin() as db:
        result = db.execute(update(Job).where(
            Job.id == job.id,
            Job.status == JobStatus.PROCESSING,
            Job.attempt_id == job.attempt_id,
            Job.lease_expires_at > func.clock_timestamp(),
        ).values(**values))
        return result.rowcount == 1


def heartbeat(job: Job, queue, receipt, stopped: Event, lost: Event):
    visibility = settings.aws_sqs_visibility_timeout
    deadline = time.monotonic() + MAX_ATTEMPT_SECONDS
    while not stopped.wait(min(visibility / 3, deadline - time.monotonic())):
        remaining = int(deadline - time.monotonic())
        if remaining <= 0:
            break
        try:
            seconds = min(visibility, remaining)
            if not update_attempt(job, lease_expires_at=func.clock_timestamp() + timedelta(seconds=seconds)):
                break
            if receipt is not None:
                queue.change_message_visibility(
                    QueueUrl=settings.aws_sqs_queue_url, ReceiptHandle=receipt, VisibilityTimeout=seconds,
                )
        except Exception:
            logger.exception("Heartbeat failed for job %s", job.id)
            break
    else:
        return
    lost.set()


def cached_result(job: Job, storage):
    with SessionLocal() as db:
        previous = db.execute(select(Job.output_s3_key, Job.result_metadata).where(
            Job.user_id == job.user_id, Job.cache_key == job.cache_key, Job.id != job.id,
            Job.status == JobStatus.COMPLETED, Job.output_s3_key.is_not(None),
        ).order_by(Job.completed_at.desc()).limit(1)).first()
    if previous is None or not previous.result_metadata:
        return None
    try:
        info = storage.head_object(Bucket=settings.aws_s3_bucket, Key=previous.output_s3_key)
    except ClientError as exc:
        if exc.response["Error"]["Code"] in {"404", "NoSuchKey", "NotFound"}:
            return None
        raise
    if info.get("Metadata", {}).get("cache-key") != job.cache_key:
        return None
    if info["ContentLength"] != previous.result_metadata["bytes"]:
        return None
    return previous.output_s3_key, previous.result_metadata, True


def render_product(source: bytes, options: dict):
    try:
        result = subprocess.run(
            [sys.executable, "-m", "app.product_task", json.dumps(options)],
            input=source, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=35, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise InvalidImage("Processing exceeded the 35-second time limit") from exc
    if result.returncode != 0:
        logger.error("Product encoder exited with code %s", result.returncode)
        raise RuntimeError("Product encoder exited unexpectedly")
    header, _, output = result.stdout.partition(b"\n")
    details = json.loads(header)
    if "error" in details:
        raise InvalidImage(details["error"])
    return output, details["extension"], details["mime"], details["metadata"]


def render_result(job: Job):
    storage = s3()
    cacheable = job.cache_key and job.cache_key.startswith(f"{PROCESSING_VERSION}:")
    if cacheable:
        cached = cached_result(job, storage)
        if cached is not None:
            return cached
    source = io.BytesIO()
    try:
        if job.cache_key:
            body = storage.get_object(Bucket=settings.aws_s3_bucket, Key=job.input_s3_key)["Body"]
            try:
                source.write(body.read(settings.max_upload_bytes + 1))
            finally:
                body.close()
            if source.tell() > settings.max_upload_bytes:
                raise InvalidImage("Original image exceeds the processing input limit")
        else:
            storage.download_fileobj(settings.aws_s3_bucket, job.input_s3_key, source, Config=s3_transfer_config())
    except ClientError as exc:
        if exc.response["Error"]["Code"] in {"404", "NoSuchKey", "NotFound"}:
            raise InvalidImage("The original image is missing") from exc
        raise

    try:
        options = json.loads(job.options_json)
    except ValueError as exc:
        raise InvalidImage("Invalid stored image options") from exc
    if not isinstance(options, dict):
        raise InvalidImage("Invalid stored image options")
    if options.get("name") == "compress" and options.get("quality") is None:
        options["quality"] = 75

    metadata = None
    if job.operation in ADVANCED:
        output, extension, content_type, metadata = render_product(source.getvalue(), options)
    else:
        output, extension, content_type = process_image(source.getvalue(), options)
        if job.cache_key:
            metadata = encoded_metadata(output)
    key = f"results/{job.user_id}/{job.id}/{job.attempt_id}/result.{extension}"
    extra = {"Metadata": {"cache-key": job.cache_key}} if cacheable else {}
    storage.put_object(Bucket=settings.aws_s3_bucket, Key=key, Body=output, ContentType=content_type, **extra)
    return key, metadata, False


def process_attempt(job: Job, queue=None, receipt=None) -> bool:
    stopped, lost = Event(), Event()
    thread = Thread(target=heartbeat, args=(job, queue, receipt, stopped, lost), daemon=True)
    thread.start()
    try:
        key, metadata, cache_hit = render_result(job)
        values = dict(status=JobStatus.COMPLETED, output_s3_key=key, result_metadata=metadata,
                      cache_hit=cache_hit, completed_at=func.clock_timestamp())
    except InvalidImage as exc:
        values = dict(status=JobStatus.FAILED, error_message=str(exc)[:1000])
    except Exception:
        logger.exception("Processing failed for job %s, attempt %s", job.id, job.attempt_id)
        if job.run_attempt_count >= MAX_ATTEMPTS:
            values = dict(status=JobStatus.FAILED, error_message="Processing attempts exhausted. You can retry this job.")
        else:
            delay = timedelta(seconds=5 * 2 ** (job.run_attempt_count - 1))
            values = dict(status=JobStatus.QUEUED, retry_at=func.clock_timestamp() + delay)
    finally:
        stopped.set()
        thread.join()

    if lost.is_set():
        return False
    values.setdefault("retry_at", None)
    return update_attempt(job, attempt_id=None, lease_expires_at=None, **values)


def process_message(message: dict, queue=None) -> bool:
    if queue is None:
        queue = sqs()
    receipt = message["ReceiptHandle"]
    try:
        job_id = UUID(message["Body"])
    except (ValueError, KeyError, TypeError, AttributeError):
        logger.warning("Discarding malformed queue message")
    else:
        job = claim(job_id)
        if job is not None and not process_attempt(job, queue, receipt):
            return False

    # PostgreSQL also schedules jobs, so duplicate or premature wakeups can be discarded.
    try:
        queue.delete_message(QueueUrl=settings.aws_sqs_queue_url, ReceiptHandle=receipt)
    except Exception:
        logger.exception("Could not acknowledge queue message")
        return False
    return True


def run(stopping: Event):
    if not settings.aws_sqs_queue_url:
        raise RuntimeError("AWS_SQS_QUEUE_URL must be configured")
    visibility = settings.aws_sqs_visibility_timeout
    if not 3 <= visibility <= MAX_ATTEMPT_SECONDS:
        raise RuntimeError("AWS_SQS_VISIBILITY_TIMEOUT must be between 3 and 900 seconds")

    queue = sqs()
    logger.info("Worker polling SQS in %s", settings.aws_region)
    recovered = False
    next_recovery = 0
    while not stopping.is_set():
        try:
            dispatched = publish_job(queue)
        except Exception:
            logger.exception("Dispatch pass failed")
            dispatched = False
        if stopping.is_set():
            break
        try:
            result = queue.receive_message(
                QueueUrl=settings.aws_sqs_queue_url,
                MaxNumberOfMessages=1,
                WaitTimeSeconds=0 if recovered or dispatched else settings.worker_poll_seconds,
                VisibilityTimeout=visibility,
            )
            for message in result.get("Messages", []):
                if not stopping.is_set():
                    process_message(message, queue)
        except Exception:
            logger.exception("Queue poll or processing failed")
            stopping.wait(5)

        if stopping.is_set() or time.monotonic() < next_recovery:
            continue
        try:
            job = claim()
            recovered = job is not None
            if job is not None:
                process_attempt(job)
            else:
                next_recovery = time.monotonic() + settings.worker_recovery_seconds
        except Exception:
            logger.exception("Database recovery pass failed")
            recovered = False
            stopping.wait(5)


def main():
    stopping = Event()
    presence_stop = Event()
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, lambda *_: stopping.set())
    presence = Thread(target=report_presence, args=(uuid4(), presence_stop), daemon=True)
    presence.start()
    try:
        run(stopping)
    finally:
        presence_stop.set()
        presence.join(timeout=5)


if __name__ == "__main__":
    main()
