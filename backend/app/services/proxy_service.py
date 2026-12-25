import asyncio
import contextlib
import ssl
import time
from datetime import datetime, timezone

from python_socks import ProxyConnectionError, ProxyError, ProxyTimeoutError
from python_socks.async_.asyncio import Proxy

from app.schemas.api import ProxyStatus


PROBE_HOST = "www.google.com"
PROBE_PORT = 443
PROBE_PATH = "/generate_204"
PROBE_TIMEOUT_SECONDS = 5.0


def _friendly_error(exc: BaseException) -> str:
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, ProxyTimeoutError)):
        return "连接超时"
    if isinstance(exc, ProxyConnectionError):
        return "无法连接代理服务器"
    if isinstance(exc, ProxyError):
        return "代理握手失败"
    if isinstance(exc, ssl.SSLError):
        return "TLS 握手失败"
    if isinstance(exc, OSError):
        return "网络不可达"
    return "检测失败"


async def _probe_google(proxy_url: str | None, timeout: float) -> int:
    """经代理（或直连）向 Google 发送一次 HTTPS 请求，返回 HTTP 状态码。"""
    context = ssl.create_default_context()
    if proxy_url:
        proxy = Proxy.from_url(proxy_url)
        sock = await proxy.connect(dest_host=PROBE_HOST, dest_port=PROBE_PORT, timeout=timeout)
        try:
            reader, writer = await asyncio.open_connection(
                host=None, port=None, ssl=context, sock=sock, server_hostname=PROBE_HOST,
            )
        except BaseException:
            sock.close()
            raise
    else:
        reader, writer = await asyncio.open_connection(
            host=PROBE_HOST, port=PROBE_PORT, ssl=context, server_hostname=PROBE_HOST,
        )
    try:
        writer.write(
            f"HEAD {PROBE_PATH} HTTP/1.1\r\nHost: {PROBE_HOST}\r\nConnection: close\r\n\r\n".encode("ascii")
        )
        await writer.drain()
        status_line = await reader.readline()
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
    parts = status_line.split()
    if len(parts) < 2 or not parts[1].isdigit():
        raise ValueError("Google 响应异常")
    return int(parts[1])


async def check_proxy(proxy_url: str | None, source: str, timeout: float = PROBE_TIMEOUT_SECONDS) -> ProxyStatus:
    """探测当前生效代理是否可用：能连通 Google 即视为可用。"""
    started = time.monotonic()
    checked_at = datetime.now(timezone.utc)
    base = {
        "configured": bool(proxy_url),
        "source": source,
        "proxy_url": proxy_url,
        "checked_at": checked_at,
    }
    try:
        status_code = await asyncio.wait_for(_probe_google(proxy_url, timeout), timeout=timeout)
    except Exception as exc:
        return ProxyStatus(**base, available=False, error=_friendly_error(exc))
    latency_ms = int((time.monotonic() - started) * 1000)
    if not 200 <= status_code < 400:
        return ProxyStatus(**base, available=False, latency_ms=latency_ms, error=f"Google 返回 HTTP {status_code}")
    return ProxyStatus(**base, available=True, latency_ms=latency_ms)
