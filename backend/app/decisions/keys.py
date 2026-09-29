"""Deterministic idempotency keys. The key is saved (decision row) BEFORE the POST, and a retry after an
outage re-sends the same key + body, so the simulator never creates a second allocation.
Keys are never freed by the sim, so every different body (alternative route, split) gets its own suffix."""


def allocation_key(rec_id: int, updated_tick: int, attempt: int = 0) -> str:
    base = f"fuelops-r{rec_id}-t{updated_tick}"
    return base if attempt == 0 else f"{base}-a{attempt}"
