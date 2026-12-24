from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import BACKEND_ROOT, Settings


class Database:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.engine = create_async_engine(
            settings.async_database_url,
            pool_pre_ping=True,
            connect_args={"init_command": "SET time_zone = '+00:00'"},
        )
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False, class_=AsyncSession)

    def migrate(self) -> None:
        Path(self.settings.data_root).mkdir(parents=True, exist_ok=True)
        config = Config(str(BACKEND_ROOT / "alembic.ini"))
        config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
        config.attributes["settings"] = self.settings
        command.upgrade(config, "head")

    async def close(self) -> None:
        await self.engine.dispose()

