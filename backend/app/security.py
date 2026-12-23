from datetime import datetime, timedelta, timezone
from pathlib import Path
import jwt
from pwdlib import PasswordHash
from .config import settings

password_hash = PasswordHash.recommended()

# SecLists xato-net-10-million-passwords-10000.txt (public-domain corpus), pinned at 2e3e92569043d24297ca6c35070078e5cf41651e.
# Refresh from Passwords/Common-Credentials in https://github.com/danielmiessler/SecLists when updating the corpus.
common_passwords = frozenset(
    password.casefold() for password in Path(__file__).with_name("common-passwords.txt").read_text(encoding="utf-8").splitlines()
)


def is_predictable_password(password: str, email: str) -> bool:
    candidate = password.strip().casefold()
    return (candidate in common_passwords
            or len(set(candidate)) <= 1
            or candidate in {email.casefold(), email.partition("@")[0].casefold(),
                             "cloudflow", "cloudflow123", "cloudflow123!"})


def hash_password(password: str) -> str:
    return password_hash.hash(password)


def verify_password(password: str, encoded: str) -> bool:
    return password_hash.verify(password, encoded)


def create_access_token(subject: str) -> str:
    expires = datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_expire_minutes)
    return jwt.encode({"sub": subject, "exp": expires}, settings.jwt_secret, algorithm="HS256")


def decode_access_token(token: str) -> str:
    payload = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"], options={"require": ["sub", "exp"]})
    subject = payload.get("sub")
    if not isinstance(subject, str):
        raise jwt.InvalidTokenError("Token subject is missing")
    return subject
