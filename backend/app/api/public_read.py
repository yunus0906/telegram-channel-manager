import asyncio
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy import func, select

from app.core.auth import AuthService
from app.core.errors import AppError
from app.db.models import (ApiAccessToken, ApiClient, ApiClientGroup, ApiGroup,
                           ApiItem, ApiItemGroup, MediaFile, Message, as_utc, utcnow)
from app.schemas.public_api import TokenRequest, aware_time
from app.services.publication import get_api_settings, item_out

router = APIRouter(prefix="/public", tags=["public-api"])


def response_headers(response: Response, origin: str | None = None) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    if origin:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"


async def authenticated(request: Request, group: ApiGroup | None = None) -> tuple[ApiClient, str | None]:
    sessions = request.app.state.db.sessions
    settings = await get_api_settings(sessions)
    if not settings.enabled:
        raise AppError(404, "not_found", "接口不可用")
    origin = request.headers.get("origin")
    api_key = request.headers.get("x-api-key")
    authorization = request.headers.get("authorization", "")
    async with sessions() as session:
        if api_key and not authorization:
            if origin:
                raise AppError(403, "server_key_in_browser", "服务端密钥不能用于浏览器请求")
            client = await session.scalar(select(ApiClient).where(ApiClient.key_hash == AuthService.token_hash(api_key),
                                                                  ApiClient.enabled.is_(True)))
            if client is None:
                raise AppError(401, "invalid_credential", "访问凭证无效")
        elif authorization.startswith("Bearer ") and not api_key:
            token = await session.get(ApiAccessToken, AuthService.token_hash(authorization[7:]))
            if token is None or as_utc(token.expires_at) <= utcnow():
                raise AppError(401, "invalid_token", "访问令牌无效或已过期")
            client = await session.get(ApiClient, token.client_id)
            if client is None or not client.enabled:
                raise AppError(401, "invalid_token", "访问令牌无效或已过期")
            if origin != token.origin or origin not in client.allowed_origins:
                raise AppError(403, "origin_forbidden", "网页来源无权访问")
            if group and group.id not in token.group_ids:
                raise AppError(404, "not_found", "分组不存在")
        else:
            raise AppError(401, "credential_required", "缺少访问凭证")
        if group:
            permitted = await session.get(ApiClientGroup, (client.id, group.id))
            if permitted is None:
                raise AppError(404, "not_found", "分组不存在")
    request.state.public_client = client
    if not request.app.state.limiter.allow(f"public:{client.id}", settings.rate_limit_per_minute, 60):
        raise AppError(429, "rate_limited", "请求过于频繁")
    return client, origin


async def active_group(request: Request, slug: str) -> ApiGroup:
    async with request.app.state.db.sessions() as session:
        group = await session.scalar(select(ApiGroup).where(ApiGroup.slug == slug, ApiGroup.enabled.is_(True)))
    if group is None:
        raise AppError(404, "not_found", "分组不存在")
    return group


@router.post("/tokens")
async def exchange_token(data: TokenRequest, request: Request, response: Response) -> dict:
    if request.headers.get("origin"):
        raise AppError(403, "server_only", "请从外部网站服务端换取令牌")
    client, _ = await authenticated(request)
    if data.origin not in client.allowed_origins:
        raise AppError(403, "origin_forbidden", "网页来源无权访问")
    async with request.app.state.db.sessions() as session:
        groups = (await session.scalars(select(ApiGroup).where(ApiGroup.slug.in_(set(data.group_slugs)),
                                                          ApiGroup.enabled.is_(True)))).all()
        if len(groups) != len(set(data.group_slugs)):
            raise AppError(404, "not_found", "分组不存在")
        for group in groups:
            if await session.get(ApiClientGroup, (client.id, group.id)) is None:
                raise AppError(404, "not_found", "分组不存在")
        import secrets
        token = secrets.token_urlsafe(48)
        settings = await get_api_settings(request.app.state.db.sessions)
        expiry = utcnow() + timedelta(minutes=settings.token_ttl_minutes)
        session.add(ApiAccessToken(token_hash=AuthService.token_hash(token), client_id=client.id,
                                   origin=data.origin, group_ids=[group.id for group in groups], expires_at=expiry))
        await session.commit()
    response_headers(response)
    return {"access_token": token, "token_type": "Bearer", "expires_at": expiry,
            "expires_in": settings.token_ttl_minutes * 60}


@router.get("/{slug}")
async def public_items(slug: str, request: Request, response: Response,
                       date_from: datetime | None = None, date_to: datetime | None = None,
                       type: str | None = None, page: int = Query(1, ge=1),
                       page_size: int = Query(30, ge=1, le=100)) -> dict:
    group = await active_group(request, slug)
    client, origin = await authenticated(request, group)
    start, end = aware_time(date_from), aware_time(date_to)
    if start and end and start > end:
        raise AppError(422, "invalid_range", "开始时间不能晚于结束时间")
    if type and type not in {"text", "image", "video", "document"}:
        raise AppError(422, "invalid_type", "内容类型无效")
    stmt = select(ApiItem).join(ApiItemGroup, ApiItemGroup.item_id == ApiItem.id).where(ApiItemGroup.group_id == group.id)
    if start:
        stmt = stmt.where(ApiItem.content_time >= as_utc(start))
    if end:
        stmt = stmt.where(ApiItem.content_time <= as_utc(end))
    if type:
        stmt = stmt.where(ApiItem.content_type == type)
    async with request.app.state.db.sessions() as session:
        total = await session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = (await session.scalars(stmt.order_by(ApiItem.content_time.desc(), ApiItem.id.desc()).offset(
            (page - 1) * page_size).limit(page_size))).all()
    payload = []
    for item in rows:
        entry = item_out(item, [], public=True)
        if entry["media"]:
            entry["media"]["download_path"] = f"/api/v1/public/{slug}/{item.id}/media"
        payload.append(entry)
    response_headers(response, origin)
    return {"items": payload, "total": total, "page": page, "page_size": page_size}


@router.get("/{slug}/{item_id}/media")
async def public_media(slug: str, item_id: str, request: Request) -> FileResponse:
    group = await active_group(request, slug)
    client, origin = await authenticated(request, group)
    async with request.app.state.db.sessions() as session:
        item = await session.get(ApiItem, item_id)
        link = await session.get(ApiItemGroup, (item_id, group.id))
        if item is None or link is None or item.source_message_id is None or not item.media_checksum:
            raise AppError(404, "media_not_found", "附件不存在")
        message = await session.get(Message, item.source_message_id)
        if message is None:
            raise AppError(404, "media_not_found", "附件不存在")
        media = await session.scalar(select(MediaFile).where(MediaFile.channel_id == message.channel_id,
                                                               MediaFile.telegram_message_id == message.telegram_message_id,
                                                               MediaFile.status == "completed",
                                                               MediaFile.checksum == item.media_checksum))
    if media is None or not media.relative_path:
        raise AppError(404, "media_not_found", "附件不存在")
    from app.core.paths import within_root
    path = within_root(request.app.state.settings.data_root, media.relative_path)
    if not path.is_file():
        raise AppError(404, "media_not_found", "附件不存在")
    from app.services.media_service import MediaService
    if await asyncio.to_thread(MediaService._checksum, path) != item.media_checksum:
        raise AppError(409, "media_changed", "附件已变化，请重新审核")
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    if origin:
        headers.update({"Access-Control-Allow-Origin": origin, "Vary": "Origin"})
    mime = media.mime_type or "application/octet-stream"
    inline = (item.content_type == "image" and mime.startswith("image/") and mime != "image/svg+xml") or (item.content_type == "video" and mime.startswith("video/"))
    return FileResponse(path, filename=Path(media.original_filename or path.name).name,
                        media_type=mime if inline else "application/octet-stream", headers=headers,
                        content_disposition_type="inline" if inline else "attachment")
