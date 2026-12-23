import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
from uuid import UUID, uuid4
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from pydantic import ValidationError
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.formparsers import MultiPartException
from starlette.responses import JSONResponse
from .auth import current_user
from .auth_limits import limit_auth
from .aws import download_s3, s3
from .config import settings
from .database import get_db
from .models import Job, JobDispatch, JobStatus, Submission, User
from .metrics import operational_metrics
from .product_processing import PROCESSING_VERSION, verified_product_format
from .product_specs import ADVANCED, PRODUCT_SPECS
from .operations import InvalidImage, SUPPORTED, verified_format
from .schemas import Credentials, CurrentUserOut, JobOut, JobSummary, OperationSpec, RegistrationCredentials, TokenOut, UploadOut
from .security import create_access_token, hash_password, is_predictable_password, verify_password

logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO), format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("cloudflow.api")


class RequestBodyLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope["path"].rstrip("/") if scope["type"] == "http" else ""
        if scope["type"] != "http" or scope["method"] != "POST" or path not in {
            "/api/v1/jobs", "/api/v1/auth/login", "/api/v1/auth/register",
        }:
            await self.app(scope, receive, send)
            return

        size = 0
        limit = 13 * 1024 * 1024 if path == "/api/v1/jobs" else 4096
        detail = ("Upload request exceeds 13 MiB including multipart overhead" if path == "/api/v1/jobs"
                  else "Authentication request exceeds 4 KiB")
        headers = dict(scope["headers"])
        length = headers.get(b"content-length", b"")
        digits = length.lstrip(b"0")
        if digits.isdigit() and (len(digits) > 8 or int(digits) > limit):
            await JSONResponse({"detail": detail}, status_code=413)(scope, receive, send)
            return

        async def limited_receive():
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > limit:
                raise MultiPartException(detail)
            return message

        async def upload_response(message):
            if size > limit and message["type"] == "http.response.start":
                message = {**message, "status": 413}
            await send(message)

        await self.app(scope, limited_receive, upload_response)


app = FastAPI(title=settings.app_name)
app.add_middleware(RequestBodyLimit)
app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins, allow_credentials=True, allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type"], expose_headers=["X-Next-Offset"])


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    if request.url.path.rstrip("/") in {"/api/v1/auth/register", "/api/v1/auth/login"}:
        errors = [{"loc": error["loc"], "type": error["type"], "msg": error["msg"]} for error in exc.errors()]
        for error in errors:
            if error["loc"] == ("body", "password") and error["type"] in {"string_too_short", "string_too_long"}:
                error["msg"] = ("Password must contain 8 to 128 characters." if request.url.path.rstrip("/").endswith("/register")
                                else "Password must contain 1 to 128 characters.")
        return JSONResponse({"detail": errors}, status_code=422)
    return await request_validation_exception_handler(request, exc)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/api/v1/auth/register", response_model=TokenOut, status_code=201, dependencies=[Depends(limit_auth)])
def register(data: RegistrationCredentials, db: Session = Depends(get_db)):
    if is_predictable_password(data.password, data.email):
        raise HTTPException(status_code=422, detail="This password is common or easy to guess. Choose a different password or passphrase.")
    user = User(email=data.email.lower(), password_hash=hash_password(data.password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="An account with this email already exists")
    db.refresh(user)
    return TokenOut(access_token=create_access_token(str(user.id)), user=user)


@app.post("/api/v1/auth/login", response_model=TokenOut, dependencies=[Depends(limit_auth)])
def login(data: Credentials, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == data.email.lower()))
    if user is None or not verify_password(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Email or password is incorrect")
    return TokenOut(access_token=create_access_token(str(user.id)), user=user)


@app.get("/api/v1/auth/me", response_model=CurrentUserOut)
def me(user: User = Depends(current_user)):
    return CurrentUserOut(id=user.id, email=user.email, is_admin=user.id in settings.admin_user_ids)


@app.post("/api/v1/jobs", response_model=UploadOut, status_code=202)
def create_jobs(files: list[UploadFile] = File(...), operation: str = Form(...), db: Session = Depends(get_db), user: User = Depends(current_user)):
    if len(operation) > 8192:
        raise HTTPException(status_code=422, detail="Operation JSON exceeds 8192 characters")
    try:
        raw = json.loads(operation)
        name = raw.get("name") if isinstance(raw, dict) else None
        if not isinstance(name, str) or name not in SUPPORTED | ADVANCED:
            raise HTTPException(status_code=422, detail="Unsupported operation")
        spec = PRODUCT_SPECS.get(name, OperationSpec).model_validate(raw)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()[0]["msg"]) from exc
    except (ValueError, RecursionError) as exc:
        raise HTTPException(status_code=422, detail="Operation must be valid JSON") from exc
    if name == "resize" and not spec.width and not spec.height:
        raise HTTPException(status_code=422, detail="Resize requires width or height")
    if name == "creator_studio" and len(files) != 1:
        raise HTTPException(status_code=422, detail="Creator Studio requires exactly one image")
    if not files:
        raise HTTPException(status_code=400, detail="Select at least one image")
    if len(files) > 5:
        raise HTTPException(status_code=413, detail="Upload at most 5 images at a time")

    sizes = [upload.file.seek(0, 2) for upload in files]
    if any(size > settings.max_upload_bytes for size in sizes) or sum(sizes) > 12 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Upload limit is 10 MiB per image and 12 MiB per batch")

    advanced = name in ADVANCED
    operation_options = spec.model_dump(exclude_none=True)
    variants = [(None, operation_options)]
    if name == "creator_studio":
        variants = [(preset.label, {"name": "smart_fit", **preset.model_dump(exclude={"label"}, exclude_none=True)})
                    for preset in spec.presets]
    reserve_jobs(db, user.id, len(files) * len(variants))

    jobs, originals = [], []
    for upload in files:
        upload.file.seek(0)
        try:
            image_format = (verified_product_format(upload.file, operation_options)
                            if advanced else verified_format(upload.file))
            steps = spec.steps if name == "workflow" else [spec]
            for step in steps:
                required = {"jpeg_to_png": "JPEG", "png_to_jpeg": "PNG"}.get(step.name)
                if required and image_format != required:
                    raise InvalidImage(f"{step.name} requires a {required} input at that step")
                image_format = {"jpeg_to_png": "PNG", "png_to_jpeg": "JPEG", "compress": "JPEG"}.get(step.name, image_format)
        except InvalidImage as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        upload.file.seek(0)
        digest = hashlib.file_digest(upload.file, "sha256").hexdigest()
        upload.file.seek(0)
        filename = Path(upload.filename or "image").name.replace("/", "_").replace(chr(92), "_")[:255] or "image"
        original_id = uuid4()
        key = f"uploads/v2/{user.id}/{original_id}/original{Path(filename).suffix.lower()}"
        originals.append(key)
        for label, options in variants:
            options = normalized_options(options)
            serialized = json.dumps(options, sort_keys=True, separators=(",", ":"))
            identity = hashlib.sha256(f"{PROCESSING_VERSION}:{user.id}:{digest}:{serialized}".encode()).hexdigest()
            cache_key = f"{PROCESSING_VERSION}:{identity}"
            jobs.append(Job(
                id=uuid4(), user_id=user.id, filename=filename, operation=name,
                options_json=serialized, input_s3_key=key, cache_key=cache_key, preset_label=label,
            ))

    attempted_keys = []
    storage = None
    try:
        storage = s3()
        for upload, size, key in zip(files, sizes, originals):
            attempted_keys.append(key)
            storage.put_object(Bucket=settings.aws_s3_bucket, Key=key,
                               Body=upload.file, ContentLength=size,
                               ContentType=upload.content_type or "application/octet-stream")
    except Exception as exc:
        logger.exception("Batch upload failed")
        cleanup_uploads(storage, attempted_keys)
        raise HTTPException(status_code=502, detail="Could not store uploaded image in S3") from exc

    try:
        db.add_all(jobs)
        db.flush()
        db.add_all(JobDispatch(job_id=job.id) for job in jobs)
        db.flush()
    except Exception as exc:
        db.rollback()
        cleanup_uploads(storage, attempted_keys)
        raise HTTPException(status_code=503, detail="Could not create processing jobs") from exc

    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        # A lost commit response can leave live jobs referencing these objects.
        logger.exception("Could not confirm job batch commit for keys %s", attempted_keys)
        raise HTTPException(status_code=503, detail="Could not confirm job submission. Check recent jobs before retrying.") from exc
    return UploadOut(jobs=jobs)


def normalized_options(options):
    name = options["name"]
    if name == "compress":
        return {"name": name, "quality": options.get("quality", 75)}
    if name == "resize":
        return {key: value for key, value in options.items() if key in {"name", "width", "height"}}
    if name in SUPPORTED:
        return {"name": name}
    if name == "workflow":
        return {"name": name, "steps": [normalized_options(step) for step in options["steps"]]}
    if name in {"smart_fit", "smart_compress"}:
        options = dict(options)
        if name == "smart_compress":
            options["name"] = "smart_fit"
        if options["format"] == "png":
            options.update(quality=90, min_quality=50)
        elif "target_bytes" not in options:
            options["min_quality"] = 50
    return options


def reserve_jobs(db: Session, owner: UUID, count: int):
    db.execute(select(User.id).where(User.id == owner).with_for_update())
    now = datetime.now(timezone.utc)
    pending = db.scalar(select(func.count()).select_from(Job).where(
        Job.user_id == owner, Job.status.in_([JobStatus.QUEUED, JobStatus.PROCESSING]),
    ))
    if pending + count > settings.user_pending_jobs:
        raise HTTPException(status_code=429, detail="Too many pending jobs", headers={"Retry-After": "30"})

    oldest = now - timedelta(days=1)
    minute, day = db.execute(select(
        func.coalesce(func.sum(Submission.job_count).filter(Submission.created_at >= now - timedelta(minutes=1)), 0),
        func.coalesce(func.sum(Submission.job_count), 0),
    ).where(Submission.user_id == owner, Submission.created_at >= oldest)).one()
    if minute + count > settings.user_jobs_per_minute or day + count > settings.user_jobs_per_day:
        raise HTTPException(status_code=429, detail="Job submission quota exceeded")
    db.execute(delete(Submission).where(Submission.user_id == owner, Submission.created_at < oldest))
    db.add(Submission(user_id=owner, created_at=now, job_count=count))


def cleanup_uploads(storage, keys):
    for key in keys:
        try:
            storage.delete_object(Bucket=settings.aws_s3_bucket, Key=key)
        except Exception:
            logger.exception("S3 cleanup failed for %s", key)


def owned_job(job_id: UUID, user: User, db: Session) -> Job:
    job = db.scalar(select(Job).where(Job.id == job_id, Job.user_id == user.id))
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@app.get("/api/v1/jobs", response_model=list[JobOut])
def list_jobs(
    response: Response, db: Session = Depends(get_db), user: User = Depends(current_user),
    q: str | None = Query(default=None, max_length=120),
    status: JobStatus | None = None,
    operation: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
    ids: list[UUID] | None = Query(default=None, max_length=16),
):
    query = select(Job).where(Job.user_id == user.id)
    if q:
        query = query.where(func.lower(Job.filename).contains(q.lower(), autoescape=True))
    if status is not None:
        query = query.where(Job.status == status)
    if operation is not None:
        query = query.where(Job.operation == operation)
    if ids is not None:
        query = query.where(Job.id.in_(ids))
    jobs = list(db.scalars(query.order_by(Job.created_at.desc(), Job.id.desc()).offset(offset).limit(limit + 1)))
    if len(jobs) > limit:
        response.headers["X-Next-Offset"] = str(offset + limit)
    return jobs[:limit]


@app.get("/api/v1/jobs/summary", response_model=JobSummary)
def job_summary(db: Session = Depends(get_db), user: User = Depends(current_user)):
    counts = dict(db.execute(
        select(Job.status, func.count()).where(Job.user_id == user.id).group_by(Job.status)
    ).all())
    return JobSummary(total=sum(counts.values()), **{status.value.lower(): counts.get(status, 0) for status in JobStatus})


@app.get("/api/v1/admin/metrics")
def admin_metrics(db: Session = Depends(get_db), user: User = Depends(current_user)):
    if user.id not in settings.admin_user_ids:
        raise HTTPException(status_code=403, detail="Administrator access required")
    return operational_metrics(db)


@app.get("/api/v1/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)):
    return owned_job(job_id, user, db)


@app.post("/api/v1/jobs/{job_id}/retry", response_model=JobOut, status_code=202)
def retry_job(job_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)):
    job = owned_job(job_id, user, db)
    if job.status != JobStatus.FAILED:
        raise HTTPException(status_code=409, detail="Only failed jobs can be retried")
    reserve_jobs(db, user.id, 1)
    result = db.execute(update(Job).where(
        Job.id == job_id,
        Job.status == JobStatus.FAILED,
        Job.attempt_count == job.attempt_count,
    ).values(
        status=JobStatus.QUEUED,
        error_message=None,
        completed_at=None,
        run_attempt_count=0,
        retry_at=None,
        attempt_id=None,
        lease_expires_at=None,
    ))
    if result.rowcount != 1:
        raise HTTPException(status_code=409, detail="Only failed jobs can be retried")
    db.execute(delete(JobDispatch).where(JobDispatch.job_id == job_id))
    db.add(JobDispatch(job_id=job_id))
    db.commit()
    db.refresh(job)
    return job


@app.get("/api/v1/jobs/{job_id}/download")
def download_job(job_id: UUID, db: Session = Depends(get_db), user: User = Depends(current_user)):
    job = owned_job(job_id, user, db)
    if job.status != JobStatus.COMPLETED or not job.output_s3_key:
        raise HTTPException(status_code=409, detail="Result is not ready")
    try:
        suffix = Path(job.output_s3_key).suffix
        name = quote(f"{Path(job.filename).stem}{suffix}", safe="")
        url = download_s3().generate_presigned_url("get_object", Params={
            "Bucket": settings.aws_s3_bucket,
            "Key": job.output_s3_key,
            "ResponseContentDisposition": f"attachment; filename*=UTF-8''{name}",
        }, ExpiresIn=settings.presigned_url_seconds)
    except Exception as exc:
        logger.exception("Could not sign result URL")
        raise HTTPException(status_code=502, detail="Could not create download link") from exc
    return {"url": url, "expires_in": settings.presigned_url_seconds}
