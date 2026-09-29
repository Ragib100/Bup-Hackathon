"""POST /api/auth/login, POST /api/auth/logout, GET /api/auth/me (docs/CONTRACTS.md §1)."""

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.api.deps import CurrentUser, Me, client_ip, session_user
from app.api.security import COOKIE, issue_token, limiter, verify_password
from app.config import settings

router = APIRouter(prefix="/api/auth", tags=["auth"])

LOGIN_LIMIT, LOGIN_WINDOW_S = 5, 60  # per (IP, username): brute force on one account is capped


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


@router.post("/login", response_model=Me)
async def login(request: Request, response: Response, body: LoginBody) -> Me:
    key = f"login:{client_ip(request)}:{body.username.lower()}"
    wait = limiter.hit(key, LOGIN_LIMIT, LOGIN_WINDOW_S)
    if wait is not None:
        raise HTTPException(429, {"code": "RATE_LIMITED", "message": f"Too many attempts, retry in {wait:.0f}s"},
                            headers={"Retry-After": str(int(wait) + 1)})
    store, users = request.app.state.store, request.app.state.users
    user = await users.get(body.username)
    if not verify_password(user.password_hash if user else None, body.password) or user is None:
        store.audit(body.username, "auth.login_failed", "user", body.username, {"ip": client_ip(request)})
        raise HTTPException(401, {"code": "UNAUTHORIZED", "message": "Invalid username or password"})
    limiter.reset(key)
    response.set_cookie(COOKIE, issue_token(user.username, user.role), max_age=settings.jwt_ttl_hours * 3600,
                        httponly=True, samesite="strict", secure=settings.cookie_secure, path="/")
    store.audit(user.username, "auth.login", "user", user.username, {"ip": client_ip(request)})
    return Me(username=user.username, role=user.role)


@router.post("/logout", response_model=Me)
async def logout(request: Request, response: Response) -> Me:
    me = session_user(request) or Me(username="", role="viewer")
    response.delete_cookie(COOKIE, path="/", httponly=True, samesite="strict", secure=settings.cookie_secure)
    if me.username:
        request.app.state.store.audit(me.username, "auth.logout", "user", me.username)
    return me


@router.get("/me", response_model=Me)
async def me(user: CurrentUser) -> Me:
    return user
