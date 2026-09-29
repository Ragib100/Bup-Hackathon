# Simple commands for the whole team. Run from the repo root. `make help` lists them.
COMPOSE = docker compose --env-file .env -f infra/docker-compose.yml
SIM ?= http://localhost:8000
UV = uv --directory backend

help:  ## Show commands
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-12s %s\n", $$1, $$2}'

env:  ## Create .env with random secrets (run once)
	@test -f .env && echo ".env already exists, not touching it" || python3 scripts/make_env.py

.env:
	@echo "No .env yet, creating one"; python3 scripts/make_env.py

infra-up: .env  ## Start only simulator + postgres + prometheus + grafana (no app build)
	$(COMPOSE) --profile sim up -d simulator-api postgres prometheus grafana

up: .env  ## Start everything (our simulator + backend + frontend + db + monitoring)
	$(COMPOSE) --profile sim up -d --build
up-app: .env  ## Backend + frontend against another sim: make up-app SIM_BASE_URL=http://host.docker.internal:8000
	SIM_BASE_URL=$(SIM_BASE_URL) $(COMPOSE) up -d --build backend frontend
deploy: .env  ## Run released images from GHCR: make deploy VERSION=v0.1.0 (rollback = previous tag)
	VERSION=$(VERSION) $(COMPOSE) -f infra/docker-compose.release.yml --profile sim up -d --no-build --wait

down: .env  ## Stop everything (data is kept)
	$(COMPOSE) --profile sim down
logs: .env  ## Follow logs
	$(COMPOSE) --profile sim logs -f --tail=100
ps: .env  ## Show running services
	$(COMPOSE) --profile sim ps

sim-up: .env  ## Start only the simulator (for local dev)
	$(COMPOSE) --profile sim up -d simulator-api
sim-run:  ## Simulator: start ticking
	curl -s -X POST $(SIM)/admin/run; echo
sim-pause:  ## Simulator: pause
	curl -s -X POST $(SIM)/admin/pause; echo
sim-step:  ## Simulator: advance one tick
	curl -s -X POST $(SIM)/admin/step; echo
sim-reset:  ## Simulator: wipe and reload scenario
	curl -s -X POST $(SIM)/admin/reset; echo
user-add:  ## Add/update a login: make user-add U=rashed ROLE=operator (asks for the password)
	$(UV) run python -m app.api.users add $(U) $(ROLE)

db-migrate:  ## Apply database migrations (needs postgres running)
	$(UV) run alembic upgrade head

chaos-demo:  ## Demo crisis via the chaos API: make chaos-demo (all) or S=1..4 / S=clear
	infra/scripts/demo_crisis.sh $(or $(S),all)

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

.PHONY: chaos-demo help env infra-up user-add db-migrate deploy up up-app down logs ps sim-up sim-run sim-pause sim-step sim-reset check-sim dev-backend dev-frontend install test lint
