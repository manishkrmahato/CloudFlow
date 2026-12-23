from datetime import datetime, timedelta, timezone

import jwt
import pytest

from app.security import create_access_token, decode_access_token, hash_password, settings, verify_password


def test_password_hash_verifies():
    stored = hash_password("long-secure-password")
    assert stored != "long-secure-password"
    assert verify_password("long-secure-password", stored)
    assert not verify_password("incorrect", stored)


def test_auth_source_uses_only_configured_proxy_and_groups_ipv6(monkeypatch):
    from ipaddress import ip_address

    from starlette.requests import Request

    from app.auth_limits import source_address
    from app.config import settings

    def request(peer, forwarded):
        return Request({"type": "http", "client": (peer, 10000),
                        "headers": [(b"x-real-ip", forwarded.encode())]})

    monkeypatch.setattr(settings, "auth_trusted_proxy_ips", [ip_address("192.0.2.1")])
    assert source_address(request("192.0.2.2", "203.0.113.4")) == "192.0.2.2"
    assert source_address(request("192.0.2.1", "203.0.113.4")) == "203.0.113.4"
    assert source_address(request("192.0.2.1", "bad, 203.0.113.4")) == "192.0.2.1"
    assert source_address(request("2001:db8:1234:1::abcd", "")) == "2001:db8:1234:1::/64"


def test_jwt_lifetime_and_expiry(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", "local-test-signing-key-with-32-bytes")
    monkeypatch.setattr(settings, "jwt_expire_minutes", 2)
    now = datetime.now(timezone.utc)
    token = create_access_token("test-user")
    claims = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    assert 118 <= claims["exp"] - now.timestamp() <= 121
    assert decode_access_token(token) == "test-user"
    expired = jwt.encode({"sub": "test-user", "exp": now - timedelta(seconds=1)},
                         settings.jwt_secret, algorithm="HS256")
    with pytest.raises(jwt.ExpiredSignatureError):
        decode_access_token(expired)
