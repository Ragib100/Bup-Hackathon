"""Deterministic idempotency keys, persisted before POST. TODO RG-06 (Ragib)."""


def allocation_key(rec_id: int, tick: int) -> str:
    return f"fuelops-r{rec_id}-t{tick}"
