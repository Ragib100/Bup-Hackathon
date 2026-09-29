"""POST /api/auth/login, POST /api/auth/logout, GET /api/auth/me. TODO SA-03 (Saif).
Already included in app/main.py."""

from fastapi import APIRouter

router = APIRouter(prefix="/api/auth", tags=["auth"])
