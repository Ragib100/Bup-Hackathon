"""FastAPI dependencies: who is calling, and are they allowed. Errors use the contract codes
UNAUTHORIZED (401), FORBIDDEN (403), RATE_LIMITED (429)."""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel

from app.api.security import COOKIE, ROLE_RANK, Role, limiter, read_token
from app.config import settings


class Me(BaseModel):
    username: str
    role: Role


def _fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


def session_user(request: Request) -> Me | None:
    token = request.cookies.get(COOKIE)
    parsed = read_token(token) if token else None
    return Me(username=parsed[0], role=parsed[1]) if parsed else None


async def current_user(request: Request) -> Me:
    me = session_user(request)
    if me is None:
        raise _fail(401, "UNAUTHORIZED", "Please log in")
    return me


CurrentUser = Annotated[Me, Depends(current_user)]


def require_role(role: Role) -> Callable[..., Awaitable[Me]]:
    async def dep(me: CurrentUser) -> Me:
        if ROLE_RANK[me.role] < ROLE_RANK[role]:
            raise _fail(403, "FORBIDDEN", f"Requires the {role} role")
        return me

    return dep


async def reader(request: Request) -> Me | None:
    """GET endpoints: login required only when AUTH_READS=true (see config)."""
    if settings.auth_reads:
        return await current_user(request)
    return session_user(request)


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def rate_limit(name: str, limit: int, window_s: float) -> Callable[..., Awaitable[None]]:
    async def dep(request: Request) -> None:
        wait = limiter.hit(f"{name}:{client_ip(request)}", limit, window_s)
        if wait is not None:
            raise HTTPException(429, {"code": "RATE_LIMITED", "message": f"Too many requests, retry in {wait:.0f}s"},
                                headers={"Retry-After": str(int(wait) + 1)})

    return dep


require_operator = require_role("operator")
require_admin = require_role("admin")
Operator = Annotated[Me, Depends(require_operator)]
Admin = Annotated[Me, Depends(require_admin)]
