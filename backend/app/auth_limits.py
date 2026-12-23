from ipaddress import IPv6Address, ip_address, ip_network
from threading import BoundedSemaphore
from time import time

from fastapi import Depends, HTTPException, Request
from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from .config import settings
from .database import get_db
from .models import AuthRateLimit

_password_slots = BoundedSemaphore(2)


def source_address(request: Request) -> str:
    try:
        address = ip_address(request.client.host if request.client else "")
    except ValueError:
        return "unknown"
    if address in settings.auth_trusted_proxy_ips:
        try:
            address = ip_address(request.headers.get("X-Real-IP", ""))
        except ValueError:
            pass
    if isinstance(address, IPv6Address):
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(ip_network((address, 64), strict=False))
    return str(address)


def consume_attempt(db: Session, scope: str, source: str, limit: int, now: int) -> bool:
    window = now // 60
    table = AuthRateLimit.__table__
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else postgres_insert
    row = insert(table).values(window=window, scope=scope, source=source, attempts=1)
    db.execute(delete(table).where(table.c.window < window - 1))
    allowed = db.scalar(row.on_conflict_do_update(
        index_elements=[table.c.window, table.c.scope, table.c.source],
        set_={"attempts": table.c.attempts + 1},
        where=table.c.attempts < limit,
    ).returning(table.c.attempts))
    db.commit()
    return allowed is not None


def limit_auth(request: Request, db: Session = Depends(get_db)):
    scope = request.url.path.rstrip("/").rsplit("/", 1)[-1]
    limit = settings.login_attempts_per_minute if scope == "login" else settings.registration_attempts_per_minute
    now = int(time())
    if not consume_attempt(db, scope, source_address(request), limit, now):
        raise HTTPException(429, "Too many authentication attempts. Try again shortly.",
                            headers={"Retry-After": str(60 - now % 60)})
    if not _password_slots.acquire(blocking=False):
        raise HTTPException(429, "Authentication is busy. Try again shortly.", headers={"Retry-After": "1"})
    try:
        yield
    finally:
        _password_slots.release()
