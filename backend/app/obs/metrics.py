"""Prometheus metrics. TODO SA-04 (Saif). Already wired in app/main.py; fill in setup_metrics()."""

from fastapi import FastAPI


def setup_metrics(app: FastAPI) -> None:
    """Attach /metrics + custom metrics (names in docs/ARCHITECTURE.md)."""


def record_fallback(component: str) -> None:
    """Increment fallback_activations_total{component}."""
