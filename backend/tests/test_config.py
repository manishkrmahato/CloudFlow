from pydantic import ValidationError
import pytest

from app.config import Settings


@pytest.mark.parametrize("secret", ["", "short", "replace-with-a-long-random-value"])
def test_production_requires_jwt_secret(monkeypatch, secret):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("JWT_SECRET", secret)

    with pytest.raises(ValidationError, match="JWT_SECRET must be at least 32 bytes"):
        Settings(_env_file=None)
