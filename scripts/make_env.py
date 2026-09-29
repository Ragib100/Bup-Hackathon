"""Create .env from .env.example, filling every empty secret with a random value. Never overwrites."""

import secrets
from pathlib import Path

root = Path(__file__).resolve().parent.parent
env, example = root / ".env", root / ".env.example"
if env.exists():
    raise SystemExit(".env already exists, not touching it")

SECRETS = {"POSTGRES_PASSWORD", "JWT_SECRET", "ADMIN_PASSWORD", "GRAFANA_ADMIN_PASSWORD"}
out = []
for line in example.read_text().splitlines():
    key, sep, rest = line.partition("=")
    if sep and key in SECRETS and not rest.split("#")[0].strip():
        line = f"{key}={secrets.token_hex(16 if key != 'JWT_SECRET' else 32)}"
    out.append(line)
env.write_text("\n".join(out) + "\n")
print("Created .env with random secrets. Logins: Grafana user 'admin' / app user 'admin', passwords are in .env")
