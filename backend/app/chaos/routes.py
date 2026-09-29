"""Admin-only proxy to simulator /admin/events|faults|faults/clear. TODO SA-06 (Saif).
Already included in app/main.py."""

from fastapi import APIRouter

router = APIRouter(prefix="/api/chaos", tags=["chaos"])
