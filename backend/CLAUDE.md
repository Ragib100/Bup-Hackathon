# backend/

Python 3.12, uv, FastAPI, Pydantic v2, SQLAlchemy 2 async, Alembic, httpx, tenacity, OR-Tools, structlog, prometheus-fastapi-instrumentator.
API contract of the simulator: `docs/SIMULATOR.md`. Design: `docs/ARCHITECTURE.md`.

```
app/
  main.py          app factory, lifespan (start SSE listener + tick loop)
  config.py        pydantic-settings (all env vars, no defaults for secrets)
  sim/             client.py (ONLY place that calls sim), models.py, stream.py
  state/           snapshot.py, repo.py
  pipeline.py      per-tick orchestration (Ragib)
  intel/           forecast, risk, detect, greedy, recommend, optimize (Rashed) · explain (Saif)
  chaos/           admin-only sim /admin proxy (Saif)
  decisions/       service.py (recommend/approve/submit/track), keys.py (idempotency)
  api/             routes_*.py, deps.py (auth/roles, Saif), schemas.py (= docs/CONTRACTS.md)
  db/              models.py, session.py
  obs/             metrics.py, logging.py
tests/             unit/ (pure, fast) · integration/ (needs sim; mark @pytest.mark.sim)
```

Rules
- async everywhere. Type hints required (mypy strict on `app/`).
- Liters are `float`, ticks are `int`, fuel is the `Fuel` StrEnum. Never use raw strings for ids/fuels in logic.
- intel/ functions are pure (snapshot in, result out) so they are unit-testable without the sim.
- Every fallback path increments `fallback_activations_total{component}` and logs `event="fallback"`.
- Log with structlog key/values, never f-strings. Never log secrets or tokens.
- New endpoint means a Pydantic request/response schema plus a role dependency.
- Integration tests: `/admin/reset`, pause, act, `/admin/step` N times, then assert. Never rely on wall-clock.
