# infra/

`docker-compose.yml` services: simulator (pinned `asifmahmoud414/bup-fuel-supply-simulator:1.0.0`), postgres:16-alpine, backend, frontend (nginx), prometheus, grafana.
Folders: `prometheus/prometheus.yml`, `grafana/provisioning/{datasources,dashboards}/`.

Rules
- Pin every image tag. Never use `latest`.
- Every service gets a `healthcheck`. Use `depends_on: condition: service_healthy`.
- Only frontend (3000), grafana (3001), and simulator (8000, dev only) publish ports. DB stays internal.
- Env comes from root `.env` (`env_file`). Add any new variable to `.env.example`.
- App containers run as a non-root user, with `read_only: true` + tmpfs where possible.
- Dashboards are provisioned as JSON files. Do not configure them by clicking in the UI.
