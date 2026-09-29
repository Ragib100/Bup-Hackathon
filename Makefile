# Simple commands for the whole team. Run from the repo root. `make help` lists them.
COMPOSE = docker compose -f infra/docker-compose.yml
SIM ?= http://localhost:8000
UV = uv --directory backend

help:  ## Show commands
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-12s %s\n", $$1, $$2}'

up:  ## Start everything (our simulator + backend + frontend)
	$(COMPOSE) --profile sim up -d --build
up-app:  ## Backend + frontend against another sim: make up-app SIM_BASE_URL=http://host.docker.internal:8000
	SIM_BASE_URL=$(SIM_BASE_URL) $(COMPOSE) up -d --build backend frontend
down:  ## Stop everything
	$(COMPOSE) --profile sim down
logs:  ## Follow logs
	$(COMPOSE) --profile sim logs -f --tail=100
ps:  ## Show running services
	$(COMPOSE) --profile sim ps

sim-up:  ## Start only the simulator (for local dev)
	$(COMPOSE) --profile sim up -d simulator-api
sim-run:  ## Simulator: start ticking
	curl -s -X POST $(SIM)/admin/run; echo
sim-pause:  ## Simulator: pause
	curl -s -X POST $(SIM)/admin/pause; echo
sim-step:  ## Simulator: advance one tick
	curl -s -X POST $(SIM)/admin/step; echo
sim-reset:  ## Simulator: wipe and reload scenario
	curl -s -X POST $(SIM)/admin/reset; echo
check-sim:  ## Judge rule: verify our code works with the simulator at SIM=<url>
	$(UV) run python -m app.sim.check $(SIM)

dev-backend:  ## Run backend locally with reload on :8080
	$(UV) run uvicorn app.main:app --reload --port 8080
dev-frontend:  ## Run frontend locally on :5173
	cd frontend && pnpm dev

install:  ## Install backend + frontend dependencies
	$(UV) sync
	cd frontend && pnpm install
test:  ## Backend unit tests
	$(UV) run pytest -q
lint:  ## Lint backend + type-check frontend
	$(UV) run ruff check . && $(UV) run mypy app
	cd frontend && pnpm lint

.PHONY: help up up-app down logs ps sim-up sim-run sim-pause sim-step sim-reset check-sim dev-backend dev-frontend install test lint
