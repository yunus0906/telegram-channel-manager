from urllib.parse import urlsplit


ProxyTuple = tuple[str, str, int]
PROXY_SCHEMES = {"http", "socks4", "socks5"}


def validate_proxy_url(value: str | None) -> str | None:
    """校验并归一化代理地址，空值返回 None。

    仅接受带端口的 http://、socks4:// 或 socks5:// 地址，不接受认证信息、
    路径或查询参数，避免把敏感信息写入日志或系统设置。
    """
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    try:
        parsed = urlsplit(value)
        valid = (parsed.scheme in PROXY_SCHEMES and parsed.hostname
                 and parsed.port and not parsed.username and not parsed.password
                 and not parsed.path and not parsed.query and not parsed.fragment)
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("代理地址必须是带端口的 http://、socks4:// 或 socks5:// 地址")
    return value


def parse_proxy_url(value: str | None) -> ProxyTuple | None:
    """把代理地址解析为 Telethon / python-socks 需要的 (scheme, host, port)。"""
    normalized = validate_proxy_url(value)
    if normalized is None:
        return None
    parsed = urlsplit(normalized)
    assert parsed.hostname is not None and parsed.port is not None
    return parsed.scheme, parsed.hostname, parsed.port
