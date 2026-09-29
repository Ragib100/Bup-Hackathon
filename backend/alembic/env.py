import asyncio

from sqlalchemy.engine import Connection

from alembic import context
from app.config import settings
from app.db.models import Base
from app.db.session import make_engine

target_metadata = Base.metadata


def run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def main() -> None:
    engine = make_engine(settings.database_url)
    async with engine.connect() as conn:
        await conn.run_sync(run)
    await engine.dispose()


if context.is_offline_mode():
    raise SystemExit("offline mode not supported; run against a live database")
asyncio.run(main())
