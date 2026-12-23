import io
from uuid import UUID
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
import app.main as main
from app.database import Base, get_db
from app.models import Job, JobDispatch, JobStatus


class FakeS3:
    def __init__(self):
        self.objects = {}
        self.signed = []

    def put_object(self, **kwargs):
        self.objects[kwargs["Key"]] = kwargs["Body"].read()

    def delete_object(self, **kwargs):
        self.objects.pop(kwargs["Key"], None)

    def generate_presigned_url(self, *_args, **kwargs):
        assert kwargs["Params"]["ResponseContentDisposition"] == "attachment; filename*=UTF-8''photo.png"
        self.signed.append(kwargs)
        return f"https://private.example/result?signature=temporary-{len(self.signed)}"


def png_bytes():
    output = io.BytesIO()
    Image.new("RGB", (8, 6), "teal").save(output, format="PNG")
    return output.getvalue()


def test_upload_body_limit_with_and_without_content_length():
    headers = {"Content-Type": "multipart/form-data; boundary=batch"}
    prefix = b'--batch\r\nContent-Disposition: form-data; name="files"; filename="x.png"\r\n\r\n'
    with TestClient(main.app) as client:
        assert client.post("/api/v1/jobs", headers={**headers, "Content-Length": str(14 * 1024 * 1024)}).status_code == 413
        response = client.post("/api/v1/jobs", headers=headers, content=iter([prefix, b"x" * (13 * 1024 * 1024)]))
        assert response.status_code == 413


def test_cors_accepts_configured_origin_and_rejects_unknown_origin():
    with TestClient(main.app) as client:
        for origin, expected in [("http://localhost:8080", 200), ("https://untrusted.example", 400)]:
            response = client.options("/api/v1/jobs", headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Authorization, Content-Type",
            })
            assert response.status_code == expected
            assert response.headers.get("access-control-allow-origin") == (origin if expected == 200 else None)


def test_registration_upload_and_owner_isolation(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, expire_on_commit=False)
    fake_s3 = FakeS3()
    monkeypatch.setattr(main, "s3", lambda: fake_s3)
    monkeypatch.setattr(main, "download_s3", lambda: fake_s3)
    monkeypatch.setattr(main.settings, "presigned_url_seconds", 8)

    def override_db():
        with TestingSession() as session:
            yield session

    main.app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(main.app) as client:
            first = client.post("/api/v1/auth/register", json={"email":"first@example.com","password":"first-secure-password"})
            second = client.post("/api/v1/auth/register", json={"email":"second@example.com","password":"second-secure-password"})
            assert first.status_code == 201
            assert second.status_code == 201
            first_headers = {"Authorization":"Bearer "+first.json()["access_token"]}
            second_headers = {"Authorization":"Bearer "+second.json()["access_token"]}

            uploaded = client.post(
                "/api/v1/jobs",
                headers=first_headers,
                files=[("files", ("photo.png", png_bytes(), "image/png"))],
                data={"operation":'{"name":"grayscale"}'},
            )
            assert uploaded.status_code == 202
            job_id = uploaded.json()["jobs"][0]["id"]
            with TestingSession() as session:
                assert session.get(JobDispatch, UUID(job_id)) is not None
            assert len(fake_s3.objects) == 1
            assert client.get("/api/v1/jobs/"+job_id, headers=first_headers).status_code == 200
            assert client.get("/api/v1/jobs/"+job_id, headers=second_headers).status_code == 404
            assert client.get("/api/v1/auth/me", headers=first_headers).json()["is_admin"] is False
            assert client.get("/api/v1/jobs", headers=first_headers, params={"ids": job_id}).json()[0]["id"] == job_id
            assert client.get("/api/v1/jobs", headers=second_headers, params={"ids": job_id}).json() == []
            summary = client.get("/api/v1/jobs/summary", headers=first_headers)
            assert summary.json() == {"total": 1, "queued": 1, "processing": 0, "completed": 0, "failed": 0}
            assert client.get("/api/v1/jobs/summary", headers=second_headers).json()["total"] == 0
            assert client.get("/api/v1/jobs/"+job_id+"/download", headers=first_headers).status_code == 409

            with TestingSession() as session:
                job = session.scalar(select(Job).where(Job.id == UUID(job_id)))
                job.status = JobStatus.COMPLETED
                job.output_s3_key = "results/test/result.png"
                session.commit()
            signed = client.get("/api/v1/jobs/"+job_id+"/download", headers=first_headers)
            assert signed.status_code == 200
            assert signed.json()["url"].startswith("https://private.example/")
            assert signed.json()["expires_in"] == fake_s3.signed[0]["ExpiresIn"] == 8
            assert client.get("/api/v1/jobs/"+job_id+"/download").status_code == 401
            assert client.get("/api/v1/jobs/"+job_id+"/download", headers=second_headers).status_code == 404
            assert len(fake_s3.signed) == 1
            regenerated = client.get("/api/v1/jobs/"+job_id+"/download", headers=first_headers)
            assert regenerated.status_code == 200
            assert regenerated.json()["url"] != signed.json()["url"]
            assert fake_s3.signed[1] == fake_s3.signed[0]
    finally:
        main.app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()
