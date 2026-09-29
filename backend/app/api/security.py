"""Password hashing (argon2), session tokens (JWT in an httpOnly cookie), role order, rate limiting."""

import secrets
import time
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
from typing import Literal

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.config import settings
from app.obs.logging import log

Role = Literal["viewer", "operator", "admin"]
ROLE_RANK: dict[str, int] = {"viewer": 0, "operator": 1, "admin": 2}
COOKIE = "fuelops_session"
ALGORITHM = "HS256"

_hasher = PasswordHasher()
_DUMMY_HASH = _hasher.hash(secrets.token_hex(16))  # verified against unknown users: same timing as a real miss

if settings.jwt_secret:
    _secret = settings.jwt_secret
else:
    _secret = secrets.token_hex(32)
    log.warning("jwt_secret_missing", effect="random secret; sessions end when the backend restarts")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def issue_token(username: str, role: str, ttl_hours: int | None = None) -> str:
    now = datetime.now(UTC)
    claims = {"sub": username, "role": role, "iat": now,
              "exp": now + timedelta(hours=ttl_hours if ttl_hours is not None else settings.jwt_ttl_hours)}
    return jwt.encode(claims, _secret, algorithm=ALGORITHM)


def read_token(token: str) -> tuple[str, str] | None:
    """(username, role) for a valid, unexpired token signed by us; None otherwise."""
    try:
        claims = jwt.decode(token, _secret, algorithms=[ALGORITHM], options={"require": ["sub", "role", "exp"]})
    except jwt.PyJWTError:
        return None
    role = claims.get("role")
    return (str(claims["sub"]), role) if role in ROLE_RANK else None


class RateLimiter:
    """Sliding-window limiter in memory (single backend instance). key → recent hit times."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def hit(self, key: str, limit: int, window_s: float) -> float | None:
        """Record a hit. Returns seconds to wait if over the limit, else None."""
        now = time.monotonic()
        q = self._hits[key]
        while q and now - q[0] > window_s:
            q.popleft()
        if len(q) >= limit:
            return window_s - (now - q[0])
        q.append(now)
        if len(self._hits) > 10_000:  # bound memory under a flood of distinct keys
            self._hits.clear()
        return None

    def reset(self, key: str) -> None:
        self._hits.pop(key, None)


limiter = RateLimiter()
