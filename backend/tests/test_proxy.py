import asyncio
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from python_socks import ProxyConnectionError, ProxyTimeoutError

from app.api import settings as settings_api_module
from app.core.proxy import parse_proxy_url, validate_proxy_url
from app.schemas.api import AppSettingsSchema, ProxyStatus
from app.services.proxy_service import _friendly_error, check_proxy
from app.services.settings_service import SettingsService
from app.telegram import client as client_module
from app.telegram.client import TelegramManager


class FakeAppSettings:
    def __init__(self, proxy_url: str | None, source: str = "settings"):
        self.proxy_url = proxy_url
        self.source = source

    async def effective_proxy(self):
        return self.proxy_url, self.source


class FakeTelegramClient:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.connected = True
        self.disconnects = 0

    def is_connected(self):
        return self.connected

    async def connect(self):
        self.connected = True

    async def disconnect(self):
        self.connected = False
        self.disconnects += 1

    def add_event_handler(self, *_args, **_kwargs):
        return None


def build_settings(tmp_path, **overrides):
    from app.core.config import Settings
    return Settings(
        _env_file=None, data_root=tmp_path, tg_api_id=1, tg_api_hash="test",
        mysql_user="test", mysql_password="test", mysql_database="test", **overrides,
    )


def legacy_session(tmp_path):
    (tmp_path / "telegram.session").touch()


def install_fake_client(monkeypatch):
    created: list[FakeTelegramClient] = []

    def factory(*args, **kwargs):
        client = FakeTelegramClient(*args, **kwargs)
        created.append(client)
        return client

    monkeypatch.setattr(client_module, "TelegramClient", factory)
    return created


# --------------------------------------------------------------------- 地址校验


@pytest.mark.parametrize("proxy_url,expected", [
    ("http://127.0.0.1:10809", ("http", "127.0.0.1", 10809)),
    (" socks5://proxy.local:1080 ", ("socks5", "proxy.local", 1080)),
    ("socks4://10.0.0.2:1080", ("socks4", "10.0.0.2", 1080)),
])
def test_parse_proxy_url_accepts_supported_schemes(proxy_url, expected):
    assert parse_proxy_url(proxy_url) == expected


@pytest.mark.parametrize("proxy_url", ["http:127.0.0.1:10809", "https://127.0.0.1:10809",
                                       "http://127.0.0.1", "http://127.0.0.1:10809/path",
                                       "http://user:pass@127.0.0.1:10809"])
def test_proxy_url_rejects_invalid_formats(proxy_url):
    with pytest.raises(ValueError):
        validate_proxy_url(proxy_url)
    with pytest.raises(ValidationError):
        AppSettingsSchema(proxy_url=proxy_url)


def test_empty_proxy_url_means_fallback_to_env():
    assert AppSettingsSchema(proxy_url="  ").proxy_url == ""
    assert validate_proxy_url(None) is None


# --------------------------------------------------------------------- Telegram 客户端代理


@pytest.mark.asyncio
async def test_telegram_manager_prefers_system_setting_over_env(tmp_path, monkeypatch):
    created = install_fake_client(monkeypatch)
    legacy_session(tmp_path)
    manager = TelegramManager(
        build_settings(tmp_path, tg_proxy_url="http://127.0.0.1:10809"),
        FakeAppSettings("socks5://127.0.0.1:1080"),
    )

    await manager.connect()

    assert created[0].kwargs["proxy"] == ("socks5", "127.0.0.1", 1080)


@pytest.mark.asyncio
async def test_telegram_manager_falls_back_to_env_when_setting_is_empty(tmp_path, monkeypatch):
    created = install_fake_client(monkeypatch)
    legacy_session(tmp_path)
    manager = TelegramManager(
        build_settings(tmp_path, tg_proxy_url="http://127.0.0.1:10809"),
        FakeAppSettings("", "env"),
    )

    await manager.connect()

    assert created[0].kwargs["proxy"] == ("http", "127.0.0.1", 10809)


@pytest.mark.asyncio
async def test_telegram_manager_rebuilds_client_after_proxy_change(tmp_path, monkeypatch):
    created = install_fake_client(monkeypatch)
    legacy_session(tmp_path)
    app_settings = FakeAppSettings("http://127.0.0.1:10809")
    manager = TelegramManager(build_settings(tmp_path), app_settings)

    await manager.connect()
    app_settings.proxy_url = "socks5://127.0.0.1:1080"
    await manager.apply_proxy_change()
    assert manager.client is None
    assert created[0].disconnects == 1

    await manager.connect()
    assert len(created) == 2
    assert created[1].kwargs["proxy"] == ("socks5", "127.0.0.1", 1080)


# --------------------------------------------------------------------- Google 连通性探测


@pytest.mark.asyncio
async def test_check_proxy_reports_success_with_latency(monkeypatch):
    async def fake_probe(_proxy_url, _timeout):
        return 204

    monkeypatch.setattr("app.services.proxy_service._probe_google", fake_probe)
    status = await check_proxy("http://127.0.0.1:10809", "settings")
    assert status.available is True
    assert status.configured is True
    assert status.source == "settings"
    assert status.proxy_url == "http://127.0.0.1:10809"
    assert status.latency_ms is not None and status.latency_ms >= 0
    assert status.error is None


@pytest.mark.asyncio
async def test_check_proxy_reports_timeout_and_unexpected_status(monkeypatch):
    async def timeout_probe(_proxy_url, _timeout):
        raise asyncio.TimeoutError

    monkeypatch.setattr("app.services.proxy_service._probe_google", timeout_probe)
    status = await check_proxy("http://127.0.0.1:10809", "settings")
    assert status.available is False
    assert status.error == "连接超时"

    async def not_found_probe(_proxy_url, _timeout):
        return 404

    monkeypatch.setattr("app.services.proxy_service._probe_google", not_found_probe)
    status = await check_proxy(None, "none")
    assert status.available is False
    assert status.configured is False
    assert status.source == "none"
    assert status.error == "Google 返回 HTTP 404"


@pytest.mark.parametrize(("exc", "expected"), [
    (ProxyTimeoutError("t"), "连接超时"),
    (ProxyConnectionError(111, "refused"), "无法连接代理服务器"),
    (OSError("down"), "网络不可达"),
    (ValueError("bad"), "检测失败"),
])
def test_friendly_proxy_errors(exc, expected):
    assert _friendly_error(exc) == expected


# --------------------------------------------------------------------- 系统设置与状态接口


class StubSettingsService(SettingsService):
    def __init__(self, proxy_url: str, settings):
        super().__init__(None, settings)
        self._values = AppSettingsSchema(proxy_url=proxy_url)

    async def get(self):
        return SimpleNamespace(values=self._values)


@pytest.mark.asyncio
async def test_effective_proxy_prefers_setting_then_env_then_direct(tmp_path):
    env_settings = build_settings(tmp_path, tg_proxy_url="http://127.0.0.1:10809")
    assert await StubSettingsService("socks5://127.0.0.1:1080", env_settings).effective_proxy() == (
        "socks5://127.0.0.1:1080", "settings")
    assert await StubSettingsService("", env_settings).effective_proxy() == ("http://127.0.0.1:10809", "env")
    assert await StubSettingsService("", build_settings(tmp_path)).effective_proxy() == (None, "none")


@pytest.mark.asyncio
async def test_proxy_status_endpoint_uses_effective_proxy_and_caches(tmp_path, monkeypatch):
    app_settings = StubSettingsService("socks5://127.0.0.1:1080", build_settings(tmp_path))
    state = SimpleNamespace(app_settings=app_settings)
    request = SimpleNamespace(app=SimpleNamespace(state=state))
    calls: list[tuple[str | None, str]] = []

    async def fake_check(proxy_url, source, timeout=5.0):
        calls.append((proxy_url, source))
        return ProxyStatus(configured=bool(proxy_url), source=source, proxy_url=proxy_url,
                           available=True, latency_ms=12, checked_at="2026-12-25T00:00:00Z")

    monkeypatch.setattr(settings_api_module, "check_proxy", fake_check)

    first = await settings_api_module.proxy_status(request)
    second = await settings_api_module.proxy_status(request)
    assert first.available is True
    assert first.source == "settings"
    assert second == first
    assert calls == [("socks5://127.0.0.1:1080", "settings")]

    app_settings._values = AppSettingsSchema(proxy_url="")
    third = await settings_api_module.proxy_status(request)
    assert third.source == "none"
    assert calls[-1] == (None, "none")
