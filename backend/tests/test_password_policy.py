import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models import User
from app.security import hash_password, settings


@pytest.fixture
def auth_client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)

    def override_db():
        with sessions() as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db, override_db)
    monkeypatch.setattr(settings, "registration_attempts_per_minute", 30)
    monkeypatch.setattr(settings, "login_attempts_per_minute", 30)
    try:
        with TestClient(app) as client:
            yield client, sessions
    finally:
        engine.dispose()


@pytest.mark.parametrize("password", ["fernquil", "72958264", "🪴fern🦋ab", "  fernquill  ", "🪴fern🦋ab" * 16])
def test_registration_and_login_boundaries(auth_client, password):
    client, sessions = auth_client
    credentials = {"email": "tester@example.com", "password": password}
    registered = client.post("/api/v1/auth/register", json=credentials)
    assert registered.status_code == 201
    with sessions() as session:
        assert session.scalar(select(User.password_hash)).startswith("$argon2id$")
    logged_in = client.post("/api/v1/auth/login", json=credentials)
    assert logged_in.status_code == 200
    assert client.get("/api/v1/auth/me", headers={"Authorization": "Bearer " + logged_in.json()["access_token"]}).status_code == 200
    assert client.post("/api/v1/auth/login", json={**credentials, "password": password[:-1] + "z"}).status_code == 401
    assert client.post("/api/v1/auth/register", json=credentials).status_code == 409


@pytest.mark.parametrize("password", ["fernqui", "🪴fern🦋ab" * 16 + "x", "", "12345678", "1234567890", "Password1", "qwerty123", "cloudflow123", "tester@example.com", "aaaaaaaaaaaa"])
def test_registration_rejections(auth_client, password):
    client, sessions = auth_client
    response = client.post("/api/v1/auth/register", json={"email": "tester@example.com", "password": password})
    assert response.status_code == 422
    detail = response.json()["detail"]
    if 8 <= len(password) <= 128:
        assert "easy to guess" in detail
    else:
        assert detail[0]["msg"] == "Password must contain 8 to 128 characters."
        assert "input" not in detail[0]
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(User)) == 0


@pytest.mark.parametrize("password", ["1234", "12345678", "password123"])
def test_legacy_passwords_can_still_log_in(auth_client, password):
    client, sessions = auth_client
    with sessions() as session:
        session.add(User(email="legacy@example.com", password_hash=hash_password(password)))
        session.commit()
    assert client.post("/api/v1/auth/login", json={"email": "legacy@example.com", "password": password}).status_code == 200


def test_authentication_rate_limits_remain_active(auth_client, monkeypatch):
    client, _ = auth_client
    monkeypatch.setattr(settings, "registration_attempts_per_minute", 2)
    monkeypatch.setattr(settings, "login_attempts_per_minute", 2)
    monkeypatch.setattr("app.auth_limits.time", lambda: 120)
    for _ in range(2):
        assert client.post("/api/v1/auth/register", json={"email": "tester@example.com", "password": "12345678"}).status_code == 422
        assert client.post("/api/v1/auth/login", json={"email": "tester@example.com", "password": "12345678"}).status_code == 401
    for route in ("register", "login"):
        response = client.post(f"/api/v1/auth/{route}", json={"email": "tester@example.com", "password": "fernquil"})
        assert response.status_code == 429
        assert response.headers["Retry-After"] == "60"
