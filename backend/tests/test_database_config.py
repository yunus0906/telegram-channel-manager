import asyncio

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import inspect, text

from app.core.config import BACKEND_ROOT, Settings
from app.db.session import Database


def test_mysql_url_escapes_credentials_and_selects_mysql_engine() -> None:
    settings = Settings(
        _env_file=None, mysql_host="db.internal", mysql_port=3307,
        mysql_user="user@name", mysql_password="p@ss:/word", mysql_database="manager",
    )
    assert settings.async_database_url.render_as_string(hide_password=False) == (
        "mysql+aiomysql://user%40name:p%40ss%3A%2Fword@db.internal:3307/manager?charset=utf8mb4"
    )
    db = Database(settings)
    assert db.engine.dialect.name == "mysql"


@pytest.mark.parametrize("missing", ["mysql_host", "mysql_user", "mysql_password", "mysql_database"])
def test_mysql_requires_connection_details(missing: str) -> None:
    values = {"mysql_host": "127.0.0.1", "mysql_user": "manager", "mysql_password": "secret", "mysql_database": "manager"}
    values[missing] = ""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)


@pytest.mark.asyncio
async def test_alembic_uses_selected_settings_instead_of_ini_url(settings) -> None:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", "invalid://")
    config.attributes["settings"] = settings
    await asyncio.to_thread(command.upgrade, config, "head")
    db = Database(settings)
    try:
        async with db.engine.connect() as connection:
            tables = await connection.run_sync(lambda sync_connection: inspect(sync_connection).get_table_names())
            assert "messages" in tables
            version = (await connection.execute(text("SELECT version_num FROM alembic_version"))).scalar()
            assert version == "0003_drop_raw_metadata"
            columns = await connection.run_sync(lambda sync_connection: {c["name"] for c in inspect(sync_connection).get_columns("messages")})
            assert "raw_metadata" not in columns
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_migrations_are_idempotent_and_connection_uses_utc(settings) -> None:
    db = Database(settings)
    try:
        await asyncio.to_thread(db.migrate)
        await asyncio.to_thread(db.migrate)
        async with db.engine.connect() as connection:
            assert (await connection.execute(text("SELECT @@session.time_zone"))).scalar() == "+00:00"
            version = (await connection.execute(text("SELECT version_num FROM alembic_version"))).scalar()
            assert version == "0003_drop_raw_metadata"
    finally:
        await db.close()
