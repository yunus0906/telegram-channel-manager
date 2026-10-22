from datetime import datetime
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator

from app.core.errors import AppError


def https_url(value: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password or parsed.fragment:
        raise ValueError("必须使用不含账号或片段的 HTTPS URL")
    return value.rstrip("/")


class GroupCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=64)
    description: str = Field(default="", max_length=1000)

    @field_validator("slug")
    @classmethod
    def reserved_slug(cls, value: str) -> str:
        if value == "tokens":
            raise ValueError("该接口标识已保留")
        return value


class GroupUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    enabled: bool = True


class ReviewAction(BaseModel):
    channel_id: str
    message_ids: list[str] = Field(min_length=1, max_length=100)
    group_ids: list[int] = Field(default_factory=list)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    summary: str | None = Field(default=None, max_length=1000)
    tags: list[str] = Field(default_factory=list, max_length=20)


class ItemCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(default="", max_length=1000)
    text: str = Field(default="", max_length=100000)
    tags: list[str] = Field(default_factory=list, max_length=20)
    links: list[str] = Field(default_factory=list, max_length=20)
    content_time: datetime
    group_ids: list[int] = Field(min_length=1)

    @field_validator("links")
    @classmethod
    def validate_links(cls, value: list[str]) -> list[str]:
        return [https_url(link) for link in value]


class ClientCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    group_ids: list[int] = Field(min_length=1)
    allowed_origins: list[str] = Field(min_length=1)

    @field_validator("allowed_origins")
    @classmethod
    def validate_origins(cls, value: list[str]) -> list[str]:
        origins = [https_url(origin) for origin in value]
        if any(urlsplit(origin).path or urlsplit(origin).query for origin in origins):
            raise ValueError("网页来源只能包含协议、域名和端口")
        return list(dict.fromkeys(origins))


class ClientUpdate(ClientCreate):
    enabled: bool = True


class PublicApiSettings(BaseModel):
    enabled: bool = False
    token_ttl_minutes: int = Field(default=10, ge=1, le=60)
    rate_limit_per_minute: int = Field(default=60, ge=1, le=10000)
    log_retention_days: int = Field(default=30, ge=1, le=365)


class TokenRequest(BaseModel):
    group_slugs: list[str] = Field(min_length=1)
    origin: str

    @field_validator("origin")
    @classmethod
    def validate_origin(cls, value: str) -> str:
        origin = https_url(value)
        parsed = urlsplit(origin)
        if parsed.path or parsed.query:
            raise ValueError("来源只能包含协议、域名和端口")
        return origin


def aware_time(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        raise AppError(422, "timezone_required", "时间必须包含时区")
    return value
