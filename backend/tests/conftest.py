import os
import re
from pathlib import Path

import pymysql
import pytest
from argon2 import PasswordHasher
from pydantic import ValidationError
from sqlalchemy.engine import make_url

from app.core.config import Settings

_TEST_DATABASE_PATTERN = re.compile(r"^tcm_test(?:_[A-Za-z0-9_]+)?$")
_TEST_ADMIN_PASSWORD_HASH = PasswordHasher().hash("admin password")


class MysqlTestDatabase:
    def __init__(self, host: str, port: int, user: str, password: str, database: str):
        if not _TEST_DATABASE_PATTERN.match(database):
            raise RuntimeError(
                "测试数据库名必须是 tcm_test 或以 tcm_test_ 开头；"
                "请检查 TCM_TEST_MYSQL_URL，默认使用同一 MySQL 实例上的 tcm_test"
            )
        self.host = host
        self.port = port
        self.user = user
        self.password = password
        self.database = database

    @classmethod
    def from_configuration(cls) -> "MysqlTestDatabase":
        configured = os.getenv("TCM_TEST_MYSQL_URL", "").strip()
        if configured:
            url = make_url(configured)
            if url.drivername != "mysql+aiomysql":
                raise RuntimeError("TCM_TEST_MYSQL_URL 必须使用 mysql+aiomysql://")
            if not url.database:
                raise RuntimeError("TCM_TEST_MYSQL_URL 必须包含测试数据库名")
            return cls(
                host=url.host or "127.0.0.1",
                port=url.port or 3306,
                user=url.username or "",
                password=url.password or "",
                database=url.database,
            )
        try:
            settings = Settings()
        except ValidationError as exc:
            raise RuntimeError(
                "需要设置 TCM_TEST_MYSQL_URL，或在 backend/.env 中配置 MYSQL_* 后再运行测试"
            ) from exc
        return cls(
            host=settings.mysql_host,
            port=settings.mysql_port,
            user=settings.mysql_user,
            password=settings.mysql_password.get_secret_value(),
            database="tcm_test",
        )

    def _connect(self, database: str | None = None):
        return pymysql.connect(
            host=self.host,
            port=self.port,
            user=self.user,
            password=self.password,
            database=database,
            charset="utf8mb4",
            autocommit=True,
            connect_timeout=5,
        )

    def create_if_missing(self) -> None:
        try:
            connection = self._connect()
        except pymysql.MySQLError as exc:
            raise RuntimeError(f"无法连接 MySQL {self.host}:{self.port}：{exc}") from exc
        try:
            with connection.cursor() as cursor:
                cursor.execute(f"CREATE DATABASE IF NOT EXISTS `{self.database}` CHARACTER SET utf8mb4")
        except pymysql.MySQLError as exc:
            raise RuntimeError(
                f"无法创建测试数据库 {self.database}：{exc}；"
                "请预先创建并授予权限，或设置 TCM_TEST_MYSQL_URL 指向已存在的 tcm_test* 数据库"
            ) from exc
        finally:
            connection.close()

    def reset(self) -> None:
        connection = self._connect(self.database)
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET FOREIGN_KEY_CHECKS=0")
                cursor.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema=%s AND table_type='BASE TABLE'",
                    (self.database,),
                )
                for (table_name,) in cursor.fetchall():
                    cursor.execute(f"DROP TABLE IF EXISTS `{table_name}`")
                cursor.execute("SET FOREIGN_KEY_CHECKS=1")
        finally:
            connection.close()

    def settings(self, data_root: Path, **overrides) -> Settings:
        values = {
            "_env_file": None,
            "data_root": data_root,
            "mysql_host": self.host,
            "mysql_port": self.port,
            "mysql_user": self.user,
            "mysql_password": self.password,
            "mysql_database": self.database,
            "admin_password_hash": _TEST_ADMIN_PASSWORD_HASH,
            "session_secret": "long-random-test-session-secret",
        }
        values.update(overrides)
        return Settings(**values)


@pytest.fixture(scope="session")
def mysql_test_database() -> MysqlTestDatabase:
    database = MysqlTestDatabase.from_configuration()
    database.create_if_missing()
    return database


@pytest.fixture
def settings(mysql_test_database: MysqlTestDatabase, tmp_path: Path) -> Settings:
    mysql_test_database.reset()
    return mysql_test_database.settings(tmp_path)
