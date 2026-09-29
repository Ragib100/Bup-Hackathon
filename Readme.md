# FuelOps: Fuel Supply Operations Platform

BUP CSE Fest 2026 Hackathon. An intelligent decision-support platform on top of the BUP Fuel Supply Simulator.
**All data is simulated. No real fuel infrastructure is accessed.**

## Quick start
```bash
make env    # creates .env with random secrets
make up     # builds + starts everything (first time is slow: downloads images)
```
| Service | URL |
|---|---|
| Operator app | http://localhost:3000 |
| Backend API docs | http://localhost:8080/docs |
| Grafana (user `admin`, password = `GRAFANA_ADMIN_PASSWORD` in `.env`) | http://localhost:3001 |
| Simulator | http://localhost:8000/docs |

## Docs
**New here? Start with [docs/SETUP.md](docs/SETUP.md).**

[Plan](docs/PLAN.md) · Tasks: [Saif](docs/tasks/SAIF.md) · [Ragib](docs/tasks/RAGIB.md) · [Rashed](docs/tasks/RASHED.md) · [Arafat](docs/tasks/ARAFAT.md)
[Brief](docs/BRIEF.md) · [Contracts](docs/CONTRACTS.md) · [Simulator](docs/SIMULATOR.md) · [Architecture](docs/ARCHITECTURE.md) · [Decisions](docs/DECISIONS.md)

Team: Saif · Ragib · Rashed · Arafat
