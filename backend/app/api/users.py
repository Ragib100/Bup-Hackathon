"""User accounts. In-memory mirror + Postgres write-through, so login keeps working if the DB is down.
CLI:  uv run python -m app.api.users add <username> <viewer|operator|admin>   (asks for the password)"""

import asyncio
import getpass
import sys
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.api.security import ROLE_RANK, hash_password
from app.config import settings
from app.db.models import UserRow
from app.obs.logging import log
from app.state.repo import Repo

MIN_PASSWORD = 10


@dataclass
class User:
    username: str
    password_hash: str
    role: str


class Users:
    def __init__(self, repo: Repo | None) -> None:
        self.repo = repo
        self._cache: dict[str, User] = {}

    async def load(self) -> None:
        if self.repo is None:
            return
        try:
            async with self.repo.sessions() as s:
                for row in (await s.scalars(select(UserRow))).all():
                    self._cache[row.username] = User(row.username, row.password_hash, row.role)
        except Exception as e:  # noqa: BLE001 - DB down: in-memory only
            log.warning("users_load_failed", error=type(e).__name__)

    async def get(self, username: str) -> User | None:
        if username in self._cache or self.repo is None:
            return self._cache.get(username)
        await self.load()  # maybe added via the CLI since startup
        return self._cache.get(username)

    async def upsert(self, username: str, password: str, role: str) -> User:
        if role not in ROLE_RANK:
            raise ValueError(f"role must be one of {sorted(ROLE_RANK)}")
        if len(password) < MIN_PASSWORD:
            raise ValueError(f"password must be at least {MIN_PASSWORD} characters")
        user = User(username, hash_password(password), role)
        self._cache[username] = user
        if self.repo is not None:
            try:
                async with self.repo.sessions() as s, s.begin():
                    stmt = insert(UserRow).values(username=username, password_hash=user.password_hash, role=role)
                    await s.execute(stmt.on_conflict_do_update(
                        index_elements=["username"], set_={"password_hash": user.password_hash, "role": role}))
            except Exception as e:  # noqa: BLE001
                log.warning("users_save_failed", username=username, error=type(e).__name__)
        return user

    async def seed_admin(self) -> None:
        """Make sure `admin` exists with ADMIN_PASSWORD (so rotating the env var rotates the password)."""
        if not settings.admin_password:
            log.warning("admin_not_seeded", reason="ADMIN_PASSWORD is empty")
            return
        from app.api.security import verify_password

        current = await self.get("admin")
        if current and current.role == "admin" and verify_password(current.password_hash, settings.admin_password):
            return
        await self.upsert("admin", settings.admin_password, "admin")
        log.info("admin_seeded")


async def _cli() -> int:
    if len(sys.argv) != 4 or sys.argv[1] != "add":
        print(__doc__)
        return 2
    username, role = sys.argv[2], sys.argv[3]
    password = getpass.getpass(f"Password for {username}: ")
    if password != getpass.getpass("Repeat password: "):
        print("Passwords do not match")
        return 1
    if not settings.db_enabled:
        print("No database configured (POSTGRES_PASSWORD empty): users would not persist")
        return 1
    repo = Repo(settings.database_url)
    try:
        await Users(repo).upsert(username, password, role)
    except ValueError as e:
        print(e)
        return 1
    finally:
        await repo.close()
    print(f"Saved user '{username}' with role '{role}'")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_cli()))
