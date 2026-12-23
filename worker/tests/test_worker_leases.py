import io
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi import HTTPException
from PIL import Image
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app import main as api
from app.models import Job, JobDispatch, JobStatus, User
from app.operations import InvalidImage
from worker import main as worker


@pytest.fixture
def postgres(monkeypatch):
    raw_url = os.environ.get("CLOUDFLOW_TEST_POSTGRES_URL")
    if not raw_url:
        pytest.skip("CLOUDFLOW_TEST_POSTGRES_URL is required for PostgreSQL integration tests")
    url = make_url(raw_url)
    assert url.drivername == "postgresql+psycopg"
    assert url.host in {"127.0.0.1", "::1"}
    assert not url.query

    schema = f"worker_test_{uuid4().hex}"
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    test_url = url.update_query_dict({"options": f"-csearch_path={schema}"})
    bind = create_engine(test_url)
    sessions = sessionmaker(bind, expire_on_commit=False)
    backend = Path(__file__).resolve().parents[2] / "backend"
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "alembic"))
    monkeypatch.setattr(worker.settings, "database_url", test_url.render_as_string(hide_password=False))
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    monkeypatch.setattr(worker.settings, "aws_sqs_queue_url", "http://127.0.0.1:1/worker-test")
    monkeypatch.setattr(worker.settings, "aws_s3_bucket", "worker-test")
    monkeypatch.setattr(worker, "s3", lambda: pytest.fail("S3 must be mocked"))
    monkeypatch.setattr(worker, "sqs", lambda: pytest.fail("SQS must be mocked"))
    try:
        yield sessions, config
    finally:
        bind.dispose()
        with engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        engine.dispose()


@pytest.fixture
def job(postgres):
    sessions, config = postgres
    command.upgrade(config, "head")
    with sessions.begin() as db:
        user = User(email="worker@example.test", password_hash="unused")
        db.add(user)
        db.flush()
        row = Job(user_id=user.id, filename="test.png", operation="grayscale",
                  options_json='{"name":"grayscale"}', input_s3_key="input.png")
        db.add(row)
    return row


def read_job(job_id):
    with worker.SessionLocal() as db:
        return db.get(Job, job_id)


def expire(job):
    with worker.SessionLocal.begin() as db:
        db.execute(text("UPDATE jobs SET lease_expires_at = now() - interval '1 second' WHERE id = :id"),
                   {"id": job.id})


def test_migration_preserves_legacy_results_and_recovers_processing(postgres):
    sessions, config = postgres
    command.upgrade(config, "0001_initial")
    user_id, completed_id, processing_id = uuid4(), uuid4(), uuid4()
    with sessions.begin() as db:
        db.execute(text("INSERT INTO users VALUES (:id, 'legacy@example.test', 'hash', now())"), {"id": user_id})
        for job_id, status, output in [
            (completed_id, "COMPLETED", "results/legacy/result.png"),
            (processing_id, "PROCESSING", None),
        ]:
            db.execute(text("""
                INSERT INTO jobs (id, user_id, filename, operation, options_json, status,
                                  input_s3_key, output_s3_key, attempt_count, created_at)
                VALUES (:id, :owner, 'test.png', 'grayscale', '{}', CAST(:status AS job_status),
                        :input, :output, 3, now())
            """), {"id": job_id, "owner": user_id, "status": status, "input": str(job_id), "output": output})

    command.upgrade(config, "head")
    assert read_job(completed_id).output_s3_key == "results/legacy/result.png"
    recovered = worker.claim()
    assert recovered.id == processing_id
    assert recovered.attempt_count == 4
    assert recovered.run_attempt_count == 1
    command.downgrade(config, "0001_initial")
    command.upgrade(config, "head")
    assert read_job(completed_id).output_s3_key == "results/legacy/result.png"


def test_simultaneous_claims_and_crash_recovery(job):
    barrier = Barrier(2)

    def contend():
        barrier.wait(timeout=5)
        return worker.claim(job.id)

    with ThreadPoolExecutor(2) as pool:
        requests = [pool.submit(contend) for _ in range(2)]
        claims = [request.result(timeout=10) for request in requests]
    original, = [claim for claim in claims if claim is not None]
    assert worker.claim() is None

    expire(job)
    replacement = worker.claim()
    assert replacement.attempt_id != original.attempt_id
    assert not worker.update_attempt(original, status=JobStatus.FAILED)
    assert read_job(job.id).attempt_id == replacement.attempt_id


def test_process_exit_after_claim_is_recovered(job, tmp_path):
    child = subprocess.run(
        [sys.executable, "-c", (
            "import os; from uuid import UUID; from worker.main import claim; "
            "assert claim(UUID(os.environ['TEST_JOB_ID'])) is not None; os._exit(17)"
        )],
        cwd=tmp_path,
        env={**os.environ, "DATABASE_URL": worker.settings.database_url, "TEST_JOB_ID": str(job.id),
             "PYTHONPATH": os.pathsep.join(sys.path)},
        timeout=15,
        check=False,
    )
    assert child.returncode == 17
    before = read_job(job.id)
    assert before.status == JobStatus.PROCESSING
    expire(job)
    assert worker.claim().attempt_id != before.attempt_id


class Queue:
    def __init__(self):
        self.deleted = []
        self.fail_delete = False
        self.on_delete = lambda: None

    def delete_message(self, **kwargs):
        self.on_delete()
        if self.fail_delete:
            raise OSError("mock acknowledgement failure")
        self.deleted.append(kwargs["ReceiptHandle"])


def test_duplicate_delivery_and_ack_failure(job, monkeypatch):
    queue = Queue()
    message = {"Body": str(job.id), "ReceiptHandle": "original"}
    rendered = []

    def render(claim):
        rendered.append(claim.attempt_id)
        assert worker.process_message({**message, "ReceiptHandle": "duplicate"}, queue)
        queue.on_delete = lambda: assert_completed(job.id)
        queue.fail_delete = True
        return "attempt-result.png", None, False

    def assert_completed(job_id):
        assert read_job(job_id).status == JobStatus.COMPLETED

    monkeypatch.setattr(worker, "render_result", render)
    assert not worker.process_message(message, queue)
    queue.fail_delete = False
    assert worker.process_message({**message, "ReceiptHandle": "redelivered"}, queue)
    assert queue.deleted == ["duplicate", "redelivered"]
    assert len(rendered) == 1


def test_uncommitted_result_is_not_acknowledged(job, monkeypatch):
    queue = Queue()
    monkeypatch.setattr(worker, "render_result", lambda _: ("unpublished.png", None, False))

    def unavailable(*args, **kwargs):
        raise OSError("mock database failure")

    monkeypatch.setattr(worker, "update_attempt", unavailable)
    with pytest.raises(OSError, match="database failure"):
        worker.process_message({"Body": str(job.id), "ReceiptHandle": "active"}, queue)
    assert queue.deleted == []
    assert read_job(job.id).output_s3_key is None
    expire(job)
    assert worker.claim().id == job.id


def test_late_upload_cannot_overwrite_completed_result(job, monkeypatch):
    objects = {}

    class Storage:
        def download_fileobj(self, bucket, key, fileobj, **kwargs):
            data = io.BytesIO()
            Image.new("RGB", (2, 2)).save(data, "PNG")
            fileobj.write(data.getvalue())

        def put_object(self, **kwargs):
            objects[kwargs["Key"]] = kwargs["Body"]

    monkeypatch.setattr(worker, "s3", Storage)
    stale = worker.claim(job.id)
    expire(job)
    current = worker.claim()
    assert worker.process_attempt(current)
    assert not worker.process_attempt(stale)
    published = read_job(job.id).output_s3_key
    assert f"/{current.attempt_id}/" in published
    assert len(objects) == 2
    assert any(f"/{stale.attempt_id}/" in key for key in objects)


@pytest.mark.parametrize("failure", [None, "sqs", "database"])
def test_visibility_heartbeat(job, monkeypatch, failure):
    monkeypatch.setattr(worker.settings, "aws_sqs_visibility_timeout", 3)
    renewed = Event()
    observed = []

    class HeartbeatQueue(Queue):
        def change_message_visibility(self, **kwargs):
            observed.append((kwargs, read_job(job.id).lease_expires_at))
            renewed.set()
            if failure == "sqs":
                raise OSError("mock visibility failure")

    if failure == "database":
        def unavailable(*args, **kwargs):
            renewed.set()
            raise OSError("mock lease renewal failure")

        monkeypatch.setattr(worker, "update_attempt", unavailable)

    queue = HeartbeatQueue()
    initial = []

    def render(claim):
        initial.append(claim.lease_expires_at)
        assert renewed.wait(timeout=5)
        return "output.png", None, False

    monkeypatch.setattr(worker, "render_result", render)
    assert worker.process_message({"Body": str(job.id), "ReceiptHandle": "active"}, queue) == (failure is None)
    if failure == "database":
        assert observed == []
    else:
        assert observed[0][0]["ReceiptHandle"] == "active"
        assert observed[0][1] > initial[0]
    assert queue.deleted == (["active"] if failure is None else [])
    if failure:
        expire(job)
        assert worker.claim().id == job.id


def test_transient_retries_and_exhausted_crashed_attempt(job, monkeypatch):
    def transient(_):
        raise TimeoutError("private infrastructure details")

    monkeypatch.setattr(worker, "render_result", transient)
    for _ in range(worker.MAX_ATTEMPTS - 1):
        assert worker.process_attempt(worker.claim())
        row = read_job(job.id)
        assert row.status == JobStatus.QUEUED
        assert row.retry_at is not None
        assert row.error_message is None
        assert worker.claim(job.id) is None
        with worker.SessionLocal.begin() as db:
            db.get(Job, job.id).retry_at = None
    assert worker.claim().run_attempt_count == worker.MAX_ATTEMPTS
    expire(job)
    assert worker.claim() is None
    assert read_job(job.id).status == JobStatus.FAILED


def test_permanent_failure_and_manual_retry_race(job, monkeypatch):
    def invalid(_):
        raise InvalidImage("invalid image")

    monkeypatch.setattr(worker, "render_result", invalid)
    assert worker.process_attempt(worker.claim())
    assert read_job(job.id).status == JobStatus.FAILED

    barrier = Barrier(2)
    owned_job = api.owned_job

    def synchronized_lookup(*args):
        row = owned_job(*args)
        barrier.wait(timeout=5)
        return row

    monkeypatch.setattr(api, "owned_job", synchronized_lookup)

    def retry():
        with worker.SessionLocal() as db:
            try:
                return api.retry_job(job.id, db=db, user=db.get(User, job.user_id)).status
            except HTTPException as exc:
                return exc.status_code

    with ThreadPoolExecutor(2) as pool:
        requests = [pool.submit(retry) for _ in range(2)]
        results = [request.result(timeout=10) for request in requests]
    assert JobStatus.QUEUED in results
    assert 409 in results
    with worker.SessionLocal() as db:
        assert db.get(JobDispatch, job.id) is not None

    claimed = worker.claim()
    assert claimed.run_attempt_count == 1
    assert claimed.attempt_count == 2
    assert read_job(job.id).status == JobStatus.PROCESSING

@pytest.mark.parametrize("failure", ["invalid", "upload", "flush", "commit-response", None])
def test_batch_submission_is_atomic(job, monkeypatch, failure):
    from fastapi import UploadFile
    from sqlalchemy import func, select

    stored = {}
    deletes = []

    class Storage:
        def put_object(self, **kwargs):
            stored[kwargs["Key"]] = kwargs["Body"].read()
            if failure == "upload" and len(stored) == 2:
                raise OSError("second upload response lost")

        def delete_object(self, **kwargs):
            deletes.append(kwargs["Key"])
            stored.pop(kwargs["Key"], None)

    monkeypatch.setattr(api, "s3", Storage)
    data = io.BytesIO()
    Image.new("RGB", (2, 2)).save(data, "PNG")
    png = data.getvalue()
    files = [UploadFile(io.BytesIO(png), filename="first.png"),
             UploadFile(io.BytesIO(b"invalid" if failure == "invalid" else png), filename="second.png")]
    with worker.SessionLocal() as db:
        user = db.get(User, job.user_id)
        if failure == "flush":
            flush = db.flush

            def fail_outbox_flush():
                if any(isinstance(row, JobDispatch) for row in db.new):
                    raise OSError("outbox insert failed")
                flush()

            monkeypatch.setattr(db, "flush", fail_outbox_flush)
        if failure == "commit-response":
            commit = db.commit

            def lose_commit_response():
                commit()
                raise OSError("commit response lost")

            monkeypatch.setattr(db, "commit", lose_commit_response)

        if failure:
            with pytest.raises(HTTPException) as exc:
                api.create_jobs(files, '{"name":"grayscale"}', db=db, user=user)
            assert exc.value.status_code == {"invalid": 422, "upload": 502, "flush": 503, "commit-response": 503}[failure]
            assert len(deletes) == (2 if failure in {"upload", "flush"} else 0)
            assert len(stored) == (2 if failure == "commit-response" else 0)
        else:
            result = api.create_jobs(files, '{"name":"grayscale"}', db=db, user=user)
            assert len(result.jobs) == len(stored) == 2

        committed = failure in {None, "commit-response"}
        assert db.scalar(select(func.count()).select_from(Job)) == (3 if committed else 1)
        assert db.scalar(select(func.count()).select_from(JobDispatch)) == (2 if committed else 0)


@pytest.fixture
def dispatch(job, monkeypatch):
    from app import queue as publisher

    monkeypatch.setattr(publisher, "SessionLocal", worker.SessionLocal)
    with worker.SessionLocal.begin() as db:
        db.add(JobDispatch(job_id=job.id))
    return publisher


@pytest.mark.parametrize("after_send", [False, True])
def test_publisher_crash_retries_and_duplicate_delivery_is_safe(job, dispatch, monkeypatch, after_send):
    sent = []

    class Publisher:
        def send_message(self, **kwargs):
            if after_send:
                sent.append(kwargs["MessageBody"])
            raise SystemExit(17)

    with pytest.raises(SystemExit):
        dispatch.publish_job(Publisher())
    assert dispatch.publish_job(type("QueuePublisher", (), {"send_message": lambda self, **kw: sent.append(kw["MessageBody"])})())
    assert len(sent) == (2 if after_send else 1)
    rendered = []

    def render(claim):
        rendered.append(claim.id)
        return "result.png", None, False

    monkeypatch.setattr(worker, "render_result", render)
    consumer = Queue()
    for index, body in enumerate(sent):
        assert worker.process_message({"Body": body, "ReceiptHandle": str(index)}, consumer)
    assert rendered == [job.id]
    with worker.SessionLocal() as db:
        assert db.get(JobDispatch, job.id) is None


def test_concurrent_publishers_and_backoff(job, dispatch):
    entered, release = Event(), Event()
    published = []

    class Publisher:
        def send_message(self, **kwargs):
            published.append(kwargs["MessageBody"])
            entered.set()
            assert release.wait(timeout=5)
            raise TimeoutError("simulated SQS error")

    with ThreadPoolExecutor(1) as pool:
        active = pool.submit(dispatch.publish_job, Publisher())
        try:
            assert entered.wait(timeout=5)
            assert not dispatch.publish_job(Publisher())
        finally:
            release.set()
        assert active.result(timeout=5)
    assert published == [str(job.id)]
    assert not dispatch.publish_job(Publisher())
    assert worker.claim().id == job.id
    with worker.SessionLocal() as db:
        assert db.get(JobDispatch, job.id).failures == 1


def test_cleanup_only_removes_old_unreferenced_attempt_objects(job, monkeypatch, capsys):
    from datetime import datetime, timedelta, timezone
    from worker import operations

    active = worker.claim(job.id)
    root = f"results/{job.user_id}/{job.id}"
    active_key = f"{root}/{active.attempt_id}/result.png"
    published = f"{root}/{uuid4()}/result.png"
    reused = f"{root}/{uuid4()}/result.webp"
    stale = f"{root}/{uuid4()}/result.png"
    recent = f"{root}/{uuid4()}/result.png"
    with worker.SessionLocal.begin() as db:
        db.get(Job, job.id).output_s3_key = published
        db.add(Job(user_id=job.user_id, filename="reused.webp", operation="smart_fit",
                   input_s3_key="reused.webp", output_s3_key=reused, status=JobStatus.COMPLETED,
                   cache_hit=True))
    now = datetime.now(timezone.utc)
    deleted = []

    class Storage:
        def get_paginator(self, _):
            return self

        def paginate(self, **kwargs):
            if kwargs["Prefix"] == "uploads/v2/":
                return
            assert kwargs["Prefix"] == "results/"
            yield {"Contents": [
                {"Key": key, "LastModified": now - timedelta(days=2)}
                for key in (active_key, published, reused, stale, f"{root}/result.png")
            ] + [{"Key": recent, "LastModified": now}]}

        def delete_object(self, **kwargs):
            deleted.append(kwargs["Key"])

    monkeypatch.setattr(operations, "SessionLocal", worker.SessionLocal)
    monkeypatch.setattr(operations, "s3", Storage)
    operations.cleanup(apply=False)
    assert json.loads(capsys.readouterr().out) == {"action": "would_delete", "key": stale}
    assert deleted == []
    operations.cleanup(apply=True)
    assert deleted == [stale]


class ProductStorage:
    def __init__(self):
        self.objects = {}
        self.downloads = 0

    def put_object(self, Key, Body, **kwargs):
        self.objects[Key] = (Body if isinstance(Body, bytes) else Body.read(), kwargs.get("Metadata", {}))

    def get_object(self, Key, **kwargs):
        self.downloads += 1
        return {"Body": io.BytesIO(self.objects[Key][0])}

    def head_object(self, Key, **kwargs):
        from botocore.exceptions import ClientError

        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "404"}}, "HeadObject")
        data, metadata = self.objects[Key]
        return {"ContentLength": len(data), "Metadata": metadata}


def submit_product(user_id, operation):
    from fastapi import UploadFile

    data = io.BytesIO()
    Image.new("RGB", (80, 60), "teal").save(data, "PNG")
    data.seek(0)
    with worker.SessionLocal() as db:
        return api.create_jobs([UploadFile(data, filename="Cover_Art.png")], json.dumps(operation),
                               db=db, user=db.get(User, user_id)).jobs


def test_creator_shared_source_and_cache_isolation(job, monkeypatch):
    storage = ProductStorage()
    monkeypatch.setattr(api, "s3", lambda: storage)
    monkeypatch.setattr(worker, "s3", lambda: storage)
    with worker.SessionLocal.begin() as db:
        another = User(email="another@example.test", password_hash="unused")
        db.add(another)

    first, second = submit_product(job.user_id, {
        "name": "creator_studio", "presets": [
            {"label": "Social", "width": 40, "height": 40, "format": "jpeg"},
            {"label": "Web", "width": 25, "height": 25, "format": "webp"},
        ],
    })
    assert first.preset_label == "Social" and second.preset_label == "Web"
    assert read_job(first.id).input_s3_key == read_job(second.id).input_s3_key
    assert len(storage.objects) == 1
    duplicate, = submit_product(job.user_id, {
        "name": "smart_fit", "height": 40, "width": 40, "quality": 90, "format": "jpeg",
    })
    isolated, = submit_product(another.id, {
        "name": "smart_fit", "height": 40, "width": 40, "format": "jpeg",
    })
    assert read_job(first.id).cache_key == read_job(duplicate.id).cache_key
    assert read_job(first.id).cache_key != read_job(isolated.id).cache_key

    with ThreadPoolExecutor(2) as pool:
        attempts = list(pool.map(worker.claim, [first.id, duplicate.id]))
    active, = [attempt for attempt in attempts if attempt]
    waiting = duplicate.id if active.id == first.id else first.id
    assert read_job(waiting).attempt_count == 0
    assert worker.process_attempt(active)
    with worker.SessionLocal.begin() as db:
        db.get(Job, waiting).retry_at = None
    assert worker.process_attempt(worker.claim(waiting))
    assert read_job(waiting).cache_hit
    assert read_job(waiting).output_s3_key == read_job(active.id).output_s3_key
    assert storage.downloads == 1
    assert worker.process_attempt(worker.claim(isolated.id))
    assert worker.process_attempt(worker.claim(second.id))
    assert storage.downloads == 3
    assert read_job(isolated.id).output_s3_key != read_job(active.id).output_s3_key
    assert read_job(second.id).result_metadata["format"] == "webp"

    del storage.objects[read_job(active.id).output_s3_key]
    fresh, = submit_product(job.user_id, {"name": "smart_fit", "width": 40, "height": 40})
    assert worker.process_attempt(worker.claim(fresh.id))
    assert not read_job(fresh.id).cache_hit
    assert storage.downloads == 4


@pytest.mark.parametrize("operation", [
    {"name": "smart_fit", "width": 30, "height": 20, "format": "gif"},
    {"name": "smart_compress", "target_bytes": 1, "quality": 30, "min_quality": 90},
    {"name": "workflow", "steps": [{"name": "jpeg_to_png"}, {"name": "png_to_jpeg"}]},
    {"name": "workflow", "steps": [{"name": "resize"}]},
    {"name": "creator_studio", "presets": []},
])
def test_malformed_product_rejected_before_storage(job, monkeypatch, operation):
    monkeypatch.setattr(api, "s3", lambda: pytest.fail("Invalid submission reached S3"))
    with pytest.raises(HTTPException) as error:
        submit_product(job.user_id, operation)
    assert error.value.status_code == 422


def test_product_failure_is_terminal_and_retriable(job, monkeypatch):
    storage = ProductStorage()
    monkeypatch.setattr(api, "s3", lambda: storage)
    monkeypatch.setattr(worker, "s3", lambda: storage)
    submitted, = submit_product(job.user_id, {"name": "smart_compress", "target_bytes": 1})
    assert worker.process_attempt(worker.claim(submitted.id))
    terminal = read_job(submitted.id)
    assert terminal.status == JobStatus.FAILED
    assert "Could not meet" in terminal.error_message
    assert terminal.output_s3_key is None
    with worker.SessionLocal() as db:
        queued = api.retry_job(submitted.id, db=db, user=db.get(User, job.user_id))
        assert queued.status == JobStatus.QUEUED
        assert db.get(JobDispatch, submitted.id) is not None


def test_concurrent_quota_reservations(job, monkeypatch):
    storage = ProductStorage()
    monkeypatch.setattr(api, "s3", lambda: storage)
    monkeypatch.setattr(api.settings, "user_pending_jobs", 5)
    operation = {"name": "smart_compress"}
    for _ in range(3):
        submit_product(job.user_id, operation)

    def submit():
        try:
            return submit_product(job.user_id, operation)
        except HTTPException as exc:
            return exc.status_code

    with ThreadPoolExecutor(2) as pool:
        attempts = list(pool.map(lambda _: submit(), range(2)))
    assert sum(attempt == 429 for attempt in attempts) == 1
    assert len(storage.objects) == 4


def test_history_and_admin_metrics(job, monkeypatch):
    from fastapi.testclient import TestClient
    from app import metrics
    from app.database import get_db
    from app.security import create_access_token

    storage = ProductStorage()
    monkeypatch.setattr(api, "s3", lambda: storage)
    with worker.SessionLocal.begin() as db:
        another = User(email="reader@example.test", password_hash="unused")
        db.add(another)
    submit_product(job.user_id, {"name": "smart_compress"})
    submit_product(job.user_id, {"name": "smart_compress"})
    submit_product(another.id, {"name": "smart_compress"})

    class QueueAttributes:
        def get_queue_attributes(self, **kwargs):
            return {"Attributes": {"ApproximateNumberOfMessages": "3"}}

    def override():
        with worker.SessionLocal() as db:
            yield db

    monkeypatch.setattr(metrics, "sqs", QueueAttributes)
    monkeypatch.setitem(api.app.dependency_overrides, get_db, override)
    monkeypatch.setattr(api.settings, "admin_user_ids", [job.user_id])
    owner = {"Authorization": "Bearer " + create_access_token(str(job.user_id))}
    other = {"Authorization": "Bearer " + create_access_token(str(another.id))}
    with TestClient(api.app) as client:
        query = {"q": "cover_", "operation": "smart_compress", "status": "QUEUED", "limit": 1}
        first = client.get("/api/v1/jobs", headers=owner, params=query)
        assert first.status_code == 200 and first.headers["X-Next-Offset"] == "1"
        second = client.get("/api/v1/jobs", headers=owner, params={**query, "offset": 1})
        assert second.status_code == 200 and "X-Next-Offset" not in second.headers
        assert first.json()[0]["id"] != second.json()[0]["id"]
        assert client.get("/api/v1/admin/metrics").status_code == 401
        assert client.get("/api/v1/admin/metrics", headers=other).status_code == 403
        report = client.get("/api/v1/admin/metrics", headers=owner)
        assert report.status_code == 200
        assert report.json()["queued_jobs"] == 4
        assert report.json()["sqs_approximate"]["ApproximateNumberOfMessages"] == "3"


def test_legacy_jobs_use_same_versioned_cache(job, monkeypatch):
    storage = ProductStorage()
    monkeypatch.setattr(api, "s3", lambda: storage)
    monkeypatch.setattr(worker, "s3", lambda: storage)
    first, = submit_product(job.user_id, {"name": "resize", "width": 32})
    second, = submit_product(job.user_id, {"name": "resize", "width": 32, "quality": 90})
    for row in (first, second):
        assert worker.process_attempt(worker.claim(row.id))
    assert storage.downloads == 1
    assert read_job(second.id).cache_hit
    assert read_job(second.id).result_metadata["width"] == 32


def test_product_encoder_timeout_is_permanent(job, monkeypatch):
    def timeout(*args, **kwargs):
        assert kwargs["timeout"] == 35
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

    monkeypatch.setattr(worker.subprocess, "run", timeout)
    with pytest.raises(InvalidImage, match="35-second"):
        worker.render_product(b"sample", {"name": "smart_fit"})


def test_product_downgrade_rejects_shared_originals(job, postgres):
    from sqlalchemy.exc import IntegrityError

    sessions, config = postgres
    with sessions.begin() as db:
        db.add(Job(user_id=job.user_id, filename="shared.png", operation="creator_studio",
                   input_s3_key=job.input_s3_key, preset_label="Second"))
    with pytest.raises(IntegrityError):
        command.downgrade(config, "0004_worker_presence")
    assert read_job(job.id).input_s3_key == job.input_s3_key


def test_orphan_upload_cleanup_waits_for_submission_lock(job, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from worker import operations

    prefix = f"uploads/v2/{job.user_id}"
    orphan = f"{prefix}/{uuid4()}/original.png"
    referenced = f"{prefix}/{uuid4()}/original.png"
    recent = f"{prefix}/{uuid4()}/original.png"
    old = datetime.now(timezone.utc) - timedelta(days=2)
    deleted = []

    class Storage:
        def get_paginator(self, _):
            return self

        def paginate(self, **kwargs):
            if kwargs["Prefix"] == "uploads/v2/":
                yield {"Contents": [
                    {"Key": orphan, "LastModified": old},
                    {"Key": referenced, "LastModified": old},
                    {"Key": recent, "LastModified": datetime.now(timezone.utc)},
                ]}

        def delete_object(self, **kwargs):
            deleted.append(kwargs["Key"])

    monkeypatch.setattr(operations, "SessionLocal", worker.SessionLocal)
    monkeypatch.setattr(operations, "s3", Storage)
    with worker.SessionLocal.begin() as db:
        db.get(User, job.user_id, with_for_update=True)
        db.get(Job, job.id).input_s3_key = referenced
        operations.cleanup(apply=True)
        assert not deleted

    operations.cleanup(apply=False)
    assert not deleted
    operations.cleanup(apply=True)
    assert deleted == [orphan]


def test_auth_limits_are_atomic_and_reset(job):
    from app.auth_limits import consume_attempt

    def consume(_):
        with worker.SessionLocal() as db:
            return consume_attempt(db, "login", "192.0.2.10", 3, 120)

    with ThreadPoolExecutor(6) as pool:
        assert sum(pool.map(consume, range(12))) == 3
    with worker.SessionLocal() as db:
        assert consume_attempt(db, "register", "192.0.2.10", 1, 120)
        assert not consume_attempt(db, "register", "192.0.2.10", 1, 120)
        assert consume_attempt(db, "login", "192.0.2.10", 3, 180)


def test_auth_endpoints_limit_attempts_and_ignore_forwarded_headers(job, monkeypatch):
    from fastapi.testclient import TestClient
    from app import auth_limits

    user = {"email": "new-user@example.com", "password": "local-secret-123"}
    monkeypatch.setattr(auth_limits.settings, "login_attempts_per_minute", 2)
    monkeypatch.setattr(auth_limits.settings, "registration_attempts_per_minute", 1)
    monkeypatch.setattr(auth_limits, "time", lambda: 122)

    def override():
        with worker.SessionLocal() as db:
            yield db

    monkeypatch.setitem(api.app.dependency_overrides, api.get_db, override)
    with TestClient(api.app) as client:
        assert client.post("/api/v1/auth/login", json=user).status_code == 401
        assert client.post("/api/v1/auth/login", json=user).status_code == 401
        limited = client.post("/api/v1/auth/login", json=user, headers={"X-Forwarded-For": "192.0.2.90"})
        assert limited.status_code == 429
        assert limited.headers["Retry-After"] == "58"
        assert client.post("/api/v1/auth/register", json=user).status_code == 201
        assert client.post("/api/v1/auth/register", json=user).status_code == 429
        assert client.post("/api/v1/auth/login", content="x" * 4097).status_code == 413
