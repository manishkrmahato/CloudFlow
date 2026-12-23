import argparse
import json
import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from app.aws import s3
from app.config import settings
from app.database import SessionLocal
from app.metrics import operational_metrics
from app.models import Job, User, WorkerPresence

logger = logging.getLogger("cloudflow.worker")


def report_presence(worker_id, stopping):
    try:
        while not stopping.is_set():
            try:
                with SessionLocal.begin() as db:
                    now = func.clock_timestamp()
                    db.execute(delete(WorkerPresence).where(WorkerPresence.expires_at <= now))
                    row = insert(WorkerPresence).values(id=worker_id, expires_at=now + timedelta(seconds=45))
                    db.execute(row.on_conflict_do_update(index_elements=[WorkerPresence.id],
                                                         set_={"expires_at": row.excluded.expires_at}))
            except Exception:
                logger.exception("Could not refresh worker presence")
            stopping.wait(15)
    finally:
        try:
            with SessionLocal.begin() as db:
                db.execute(delete(WorkerPresence).where(WorkerPresence.id == worker_id))
        except Exception:
            logger.exception("Could not clear worker presence")


def metrics():
    with SessionLocal() as db:
        print(json.dumps(operational_metrics(db), default=str))


def cleanup(apply: bool):
    storage = s3()
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    for page in storage.get_paginator("list_objects_v2").paginate(Bucket=settings.aws_s3_bucket, Prefix="results/"):
        for item in page.get("Contents", []):
            key = item["Key"]
            parts = key.split("/")
            if len(parts) != 5 or item["LastModified"] >= cutoff or parts[4] not in {
                "result.jpg", "result.png", "result.webp",
            }:
                continue
            try:
                owner, job_id, attempt = map(UUID, parts[1:4])
            except ValueError:
                continue
            with SessionLocal.begin() as db:
                job = db.get(Job, job_id, with_for_update=True)
                if job is None or job.user_id != owner or job.attempt_id == attempt:
                    continue
                if db.scalar(select(Job.id).where(
                    (Job.output_s3_key == key) | (Job.input_s3_key == key),
                ).limit(1)) is not None:
                    continue
                print(json.dumps({"action": "delete" if apply else "would_delete", "key": key}))
                if apply:
                    storage.delete_object(Bucket=settings.aws_s3_bucket, Key=key)
    for page in storage.get_paginator("list_objects_v2").paginate(Bucket=settings.aws_s3_bucket, Prefix="uploads/v2/"):
        for item in page.get("Contents", []):
            key = item["Key"]
            parts = key.split("/")
            if len(parts) != 5 or item["LastModified"] >= cutoff or not parts[4].startswith("original"):
                continue
            try:
                owner, _ = map(UUID, parts[2:4])
            except ValueError:
                continue
            with SessionLocal.begin() as db:
                # Submission holds this lock from quota reservation through commit.
                if db.scalar(select(User.id).where(User.id == owner).with_for_update(skip_locked=True)) is None:
                    continue
                if db.scalar(select(Job.id).where(
                    (Job.input_s3_key == key) | (Job.output_s3_key == key),
                ).limit(1)) is not None:
                    continue
                print(json.dumps({"action": "delete" if apply else "would_delete", "key": key}))
                if apply:
                    storage.delete_object(Bucket=settings.aws_s3_bucket, Key=key)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("metrics")
    cleaner = commands.add_parser("cleanup")
    cleaner.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.command == "metrics":
        metrics()
    else:
        cleanup(args.apply)
