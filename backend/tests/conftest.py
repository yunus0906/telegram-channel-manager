import pytest


@pytest.fixture(autouse=True)
def isolate_local_database_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DB_TYPE", "sqlite")
    monkeypatch.delenv("DATABASE_URL", raising=False)
