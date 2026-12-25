import asyncio
import secrets
import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import parse_telegram_id, require_admin, require_csrf
from app.core.auth import AuthService
from app.core.errors import AppError
from app.core.paths import within_root
from app.core.text import escape_like
from app.db.models import (ApiAccessLog, ApiAccessToken, ApiClient, ApiClientGroup, ApiGroup, ApiItem,
                           ApiItemGroup, ApiReviewDecision, Channel, Message, as_utc, utcnow)
from app.schemas.public_api import (ClientCreate, ClientUpdate, GroupCreate, GroupUpdate, ItemCreate,
                                    PublicApiSettings, ReviewAction, aware_time)
from app.services.media_service import MediaService
from app.services.publication import (content_type, fingerprint, get_api_settings, item_group_ids,
                                      item_out, media_by_message_ids, put_api_settings)

router = APIRouter(prefix="/api", tags=["public-api-admin"])


def group_out(group: ApiGroup, count: int = 0) -> dict:
    return {"id": group.id, "slug": group.slug, "name": group.name, "description": group.description,
            "enabled": group.enabled, "item_count": count, "created_at": as_utc(group.created_at)}


async def valid_groups(session, ids: list[int]) -> list[ApiGroup]:
    unique = set(ids)
    rows = (await session.scalars(select(ApiGroup).where(ApiGroup.id.in_(unique)))).all()
    if not unique or len(rows) != len(unique):
        raise AppError(422, "invalid_groups", "选择的分组不存在")
    return rows


async def replace_item_groups(session, item_id: str, ids: list[int]) -> None:
    await session.execute(delete(ApiItemGroup).where(ApiItemGroup.item_id == item_id))
    session.add_all(ApiItemGroup(item_id=item_id, group_id=group_id) for group_id in set(ids))


async def set_item_groups(session, item_id: str, ids: list[int]) -> None:
    await valid_groups(session, ids)
    await replace_item_groups(session, item_id, ids)


@router.get("/groups", dependencies=[Depends(require_admin)])
async def groups(request: Request) -> list[dict]:
    async with request.app.state.db.sessions() as session:
        rows = (await session.execute(select(ApiGroup, func.count(ApiItemGroup.item_id)).outerjoin(
            ApiItemGroup, ApiItemGroup.group_id == ApiGroup.id).group_by(ApiGroup.id).order_by(ApiGroup.id))).all()
    return [group_out(group, count) for group, count in rows]


@router.post("/groups", status_code=201, dependencies=[Depends(require_csrf)])
async def create_group(data: GroupCreate, request: Request) -> dict:
    async with request.app.state.db.sessions() as session:
        group = ApiGroup(**data.model_dump())
        session.add(group)
        try:
            await session.commit()
        except IntegrityError as exc:
            raise AppError(409, "slug_exists", "分组标识已存在") from exc
        await session.refresh(group)
    return group_out(group)


@router.put("/groups/{group_id}", dependencies=[Depends(require_csrf)])
async def update_group(group_id: int, data: GroupUpdate, request: Request) -> dict:
    async with request.app.state.db.sessions() as session:
        group = await session.get(ApiGroup, group_id)
        if group is None:
            raise AppError(404, "group_not_found", "分组不存在")
        for key, value in data.model_dump().items():
            setattr(group, key, value)
        await session.commit()
        return group_out(group)


@router.get("/review", dependencies=[Depends(require_admin)])
async def review_queue(request: Request, channel_id: str, page: int = Query(1, ge=1),
                       page_size: int = Query(30, ge=1, le=100), status: str = "all",
                       type: str | None = None, date_from: datetime | None = None,
                       date_to: datetime | None = None) -> dict:
    chat_id = parse_telegram_id(channel_id)
    if status not in {"all", "pending", "approved", "rejected", "changed"}:
        raise AppError(422, "invalid_status", "审核状态无效")
    if type and type not in {"text", "image", "video", "document"}:
        raise AppError(422, "invalid_type", "消息类型无效")
    start, end = aware_time(date_from), aware_time(date_to)
    if start and end and start > end:
        raise AppError(422, "invalid_range", "开始时间不能晚于结束时间")
    async with request.app.state.db.sessions() as session:
        channel = await session.scalar(select(Channel).where(Channel.telegram_chat_id == chat_id, Channel.is_managed.is_(True)))
        if channel is None:
            raise AppError(404, "channel_not_found", "频道不存在")
        base_from = (select(
            Message.telegram_message_id, Message.text, Message.message_date, Message.media_type, Message.edit_date,
            ApiItem.id.label("item_id"), ApiItem.source_fingerprint,
            ApiReviewDecision.status.label("decision_status"),
        ).select_from(Message).outerjoin(
            ApiItem, ApiItem.source_message_id == Message.id).outerjoin(
            ApiReviewDecision, ApiReviewDecision.source_message_id == Message.id).where(Message.channel_id == channel.id))
        if type == "text":
            base_from = base_from.where(Message.media_type.is_(None))
        elif type:
            base_from = base_from.where(Message.media_type == ("photo" if type == "image" else type))
        if start:
            base_from = base_from.where(Message.message_date >= as_utc(start))
        if end:
            base_from = base_from.where(Message.message_date <= as_utc(end))
        order = (Message.message_date.desc(), Message.id.desc())
        selected = []
        if status in {"all", "pending", "rejected"}:
            stmt = base_from
            if status == "pending":
                stmt = stmt.where(ApiItem.id.is_(None), or_(ApiReviewDecision.status.is_(None),
                                                            ApiReviewDecision.status == "pending"))
            elif status == "rejected":
                stmt = stmt.where(ApiItem.id.is_(None), ApiReviewDecision.status == "rejected")
            total = await session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
            rows = (await session.execute(stmt.order_by(*order).offset((page - 1) * page_size).limit(page_size))).all()
            if status == "all":
                for row in rows:
                    if row.item_id and row.source_fingerprint != fingerprint(row):
                        state = "changed"
                    elif row.item_id:
                        state = "approved"
                    else:
                        state = row.decision_status or "pending"
                    selected.append((row, state))
            else:
                selected = [(row, status) for row in rows]
        else:
            total = 0
            start_index = (page - 1) * page_size
            stmt = base_from.where(ApiItem.id.is_not(None)).order_by(*order)
            stream = await session.stream(stmt)
            async for row in stream:
                state = "changed" if row.source_fingerprint != fingerprint(row) else "approved"
                if state != status:
                    continue
                if start_index <= total < start_index + page_size:
                    selected.append((row, state))
                total += 1
        media_by_id = await media_by_message_ids(
            session, channel.id, [row.telegram_message_id for row, _ in selected if row.media_type]
        )
        output = []
        for row, state in selected:
            media = media_by_id.get(row.telegram_message_id) if row.media_type else None
            ready = bool(media and media.relative_path and within_root(
                request.app.state.settings.data_root, media.relative_path).is_file())
            output.append({"message_id": str(row.telegram_message_id), "text": row.text,
                           "message_date": as_utc(row.message_date), "media_type": row.media_type,
                           "media_ready": ready, "status": state, "item_id": row.item_id})
    return {"items": output, "total": total,
            "page": page, "page_size": page_size}


@router.post("/review/approve", dependencies=[Depends(require_csrf)])
async def approve(data: ReviewAction, request: Request) -> dict:
    if not data.group_ids:
        raise AppError(422, "invalid_groups", "请选择发布分组")
    if (data.title is not None or data.summary is not None or data.tags) and len(data.message_ids) != 1:
        raise AppError(422, "bulk_metadata", "批量审核不能共用标题、摘要或标签")
    chat_id = parse_telegram_id(data.channel_id)
    message_ids = [parse_telegram_id(value, positive=True) for value in data.message_ids]
    if len(set(message_ids)) != len(message_ids):
        raise AppError(422, "duplicate_messages", "消息列表重复")
    async with request.app.state.db.sessions() as session:
        async with session.begin():
            channel = await session.scalar(select(Channel).where(Channel.telegram_chat_id == chat_id, Channel.is_managed.is_(True)))
            if channel is None:
                raise AppError(404, "channel_not_found", "频道不存在")
            await valid_groups(session, data.group_ids)
            messages = (await session.scalars(select(Message).where(
                Message.channel_id == channel.id, Message.telegram_message_id.in_(message_ids)))).all()
            if len(messages) != len(message_ids):
                raise AppError(404, "message_not_found", "某条消息不存在")
            media_by_id = await media_by_message_ids(
                session, channel.id, [message.telegram_message_id for message in messages if message.media_type]
            )
            for message in messages:
                media = media_by_id.get(message.telegram_message_id) if message.media_type else None
                kind = content_type(message.media_type)
                if kind != "text":
                    if media is None or not media.relative_path or not media.checksum:
                        raise AppError(409, "media_not_ready", "请先下载并预览附件")
                    try:
                        path = within_root(request.app.state.settings.data_root, media.relative_path)
                    except ValueError as exc:
                        raise AppError(409, "media_not_ready", "请先下载并预览附件") from exc
                    if not path.is_file():
                        raise AppError(409, "media_not_ready", "请先下载并预览附件")
                    if await asyncio.to_thread(MediaService.checksum, path) != media.checksum:
                        raise AppError(409, "media_changed", "附件已变化，请重新下载并预览")
                item = await session.scalar(select(ApiItem).where(ApiItem.source_message_id == message.id))
                if item is None:
                    item = ApiItem(id=str(uuid.uuid4()), source_message_id=message.id)
                    session.add(item)
                lines = [line.strip() for line in message.text.splitlines() if line.strip()]
                item.title = data.title or (lines[0][:200] if lines else f"消息 {message.telegram_message_id}")
                item.summary = data.summary if data.summary is not None else message.text[:240]
                item.text = message.text
                item.tags = data.tags
                item.links = []
                item.content_time = as_utc(message.message_date)
                item.content_type = kind
                item.source_fingerprint = fingerprint(message)
                item.media_name = media.original_filename if media else None
                item.media_mime = media.mime_type if media else None
                item.media_size = media.size_bytes if media else None
                item.media_checksum = media.checksum if media else None
                item.updated_at = utcnow()
                existing_groups = await item_group_ids(session, item.id)
                await replace_item_groups(session, item.id, existing_groups + data.group_ids)
                decision = await session.get(ApiReviewDecision, message.id)
                if decision is None:
                    session.add(ApiReviewDecision(source_message_id=message.id, status="approved"))
                else:
                    decision.status = "approved"
    return {"approved_count": len(messages)}


@router.post("/review/reject", dependencies=[Depends(require_csrf)])
async def reject(data: ReviewAction, request: Request) -> dict:
    return await review_decision(data, request, "rejected")


@router.post("/review/restore", dependencies=[Depends(require_csrf)])
async def restore(data: ReviewAction, request: Request) -> dict:
    return await review_decision(data, request, "pending")


async def review_decision(data: ReviewAction, request: Request, status: str) -> dict:
    chat_id = parse_telegram_id(data.channel_id)
    ids = [parse_telegram_id(value, positive=True) for value in data.message_ids]
    async with request.app.state.db.sessions() as session:
        async with session.begin():
            channel = await session.scalar(select(Channel).where(Channel.telegram_chat_id == chat_id, Channel.is_managed.is_(True)))
            if channel is None:
                raise AppError(404, "channel_not_found", "频道不存在")
            messages = (await session.scalars(select(Message).where(Message.channel_id == channel.id,
                                                                Message.telegram_message_id.in_(ids)))).all()
            if len(messages) != len(set(ids)):
                raise AppError(404, "message_not_found", "某条消息不存在")
            for message in messages:
                decision = await session.get(ApiReviewDecision, message.id)
                if decision is None:
                    session.add(ApiReviewDecision(source_message_id=message.id, status=status))
                else:
                    decision.status = status
                if status in {"rejected", "pending"}:
                    item = await session.scalar(select(ApiItem).where(ApiItem.source_message_id == message.id))
                    if item:
                        await session.delete(item)
    return {"updated_count": len(messages)}


@router.get("/items", dependencies=[Depends(require_admin)])
async def items(request: Request, group_id: int | None = None, page: int = Query(1, ge=1),
                page_size: int = Query(30, ge=1, le=100), type: str | None = None,
                q: str = Query("", max_length=200)) -> dict:
    stmt = select(ApiItem)
    if group_id:
        stmt = stmt.join(ApiItemGroup, ApiItemGroup.item_id == ApiItem.id).where(ApiItemGroup.group_id == group_id)
    if type:
        if type not in {"text", "image", "video", "document"}:
            raise AppError(422, "invalid_type", "内容类型无效")
        stmt = stmt.where(ApiItem.content_type == type)
    if q:
        stmt = stmt.where(ApiItem.title.ilike(f"%{escape_like(q)}%", escape="\\"))
    async with request.app.state.db.sessions() as session:
        total = await session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = (await session.scalars(stmt.order_by(ApiItem.content_time.desc(), ApiItem.id.desc()).offset(
            (page - 1) * page_size).limit(page_size))).all()
        payload = [item_out(item, await item_group_ids(session, item.id)) for item in rows]
    return {"items": payload, "total": total, "page": page, "page_size": page_size}


async def save_manual(session, item: ApiItem, data: ItemCreate) -> None:
    aware_time(data.content_time)
    item.title = data.title
    item.summary = data.summary
    item.text = data.text
    item.tags = data.tags
    item.links = data.links
    item.content_time = as_utc(data.content_time)
    item.content_type = "text"
    item.updated_at = utcnow()
    await session.flush()
    await set_item_groups(session, item.id, data.group_ids)


@router.post("/items", status_code=201, dependencies=[Depends(require_csrf)])
async def create_item(data: ItemCreate, request: Request) -> dict:
    async with request.app.state.db.sessions() as session:
        async with session.begin():
            item = ApiItem(id=str(uuid.uuid4()))
            session.add(item)
            await save_manual(session, item, data)
        return item_out(item, await item_group_ids(session, item.id))


@router.put("/items/{item_id}", dependencies=[Depends(require_csrf)])
async def update_item(item_id: str, data: ItemCreate, request: Request) -> dict:
    async with request.app.state.db.sessions() as session:
        async with session.begin():
            item = await session.get(ApiItem, item_id)
            if item is None:
                raise AppError(404, "item_not_found", "接口数据不存在")
            if item.source_message_id is not None:
                await valid_groups(session, data.group_ids)
                item.title, item.summary, item.tags, item.links = data.title, data.summary, data.tags, data.links
                item.text, item.content_time = data.text, as_utc(aware_time(data.content_time))
                await replace_item_groups(session, item.id, data.group_ids)
            else:
                await save_manual(session, item, data)
        return item_out(item, await item_group_ids(session, item.id))


@router.delete("/items/{item_id}/groups/{group_id}", dependencies=[Depends(require_csrf)])
async def remove_item_group(item_id: str, group_id: int, request: Request) -> dict:
    async with request.app.state.db.sessions() as session:
        link = await session.get(ApiItemGroup, (item_id, group_id))
        if link is None:
            raise AppError(404, "item_not_found", "该分组没有这条内容")
        await session.delete(link)
        await session.flush()
        if not await item_group_ids(session, item_id):
            item = await session.get(ApiItem, item_id)
            if item.source_message_id is not None:
                decision = await session.get(ApiReviewDecision, item.source_message_id)
                if decision:
                    decision.status = "pending"
            await session.delete(item)
        await session.commit()
    return {"ok": True}


@router.get("/settings", dependencies=[Depends(require_admin)])
async def api_settings(request: Request) -> PublicApiSettings:
    return await get_api_settings(request.app.state.db.sessions)


@router.put("/settings", dependencies=[Depends(require_csrf)])
async def update_api_settings(data: PublicApiSettings, request: Request) -> PublicApiSettings:
    return await put_api_settings(request.app.state.db.sessions, data)


async def client_out(session, client: ApiClient) -> dict:
    ids = list((await session.scalars(select(ApiClientGroup.group_id).where(ApiClientGroup.client_id == client.id))).all())
    return {"id": client.id, "name": client.name, "group_ids": ids, "allowed_origins": client.allowed_origins,
            "enabled": client.enabled, "created_at": as_utc(client.created_at)}


@router.get("/clients", dependencies=[Depends(require_admin)])
async def clients(request: Request) -> list[dict]:
    async with request.app.state.db.sessions() as session:
        rows = (await session.scalars(select(ApiClient).order_by(ApiClient.created_at.desc()))).all()
        return [await client_out(session, row) for row in rows]


@router.post("/clients", status_code=201, dependencies=[Depends(require_csrf)])
async def create_client(data: ClientCreate, request: Request) -> dict:
    key = secrets.token_urlsafe(48)
    async with request.app.state.db.sessions() as session:
        async with session.begin():
            await valid_groups(session, data.group_ids)
            client = ApiClient(id=str(uuid.uuid4()), name=data.name, key_hash=AuthService.token_hash(key),
                               allowed_origins=data.allowed_origins)
            session.add(client)
            session.add_all(ApiClientGroup(client_id=client.id, group_id=group_id) for group_id in set(data.group_ids))
        result = await client_out(session, client)
    return {**result, "api_key": key}


@router.put("/clients/{client_id}", dependencies=[Depends(require_csrf)])
async def update_client(client_id: str, data: ClientUpdate, request: Request) -> dict:
    async with request.app.state.db.sessions() as session:
        async with session.begin():
            client = await session.get(ApiClient, client_id)
            if client is None:
                raise AppError(404, "client_not_found", "凭证不存在")
            await valid_groups(session, data.group_ids)
            client.name, client.allowed_origins, client.enabled = data.name, data.allowed_origins, data.enabled
            await session.execute(delete(ApiClientGroup).where(ApiClientGroup.client_id == client.id))
            session.add_all(ApiClientGroup(client_id=client.id, group_id=group_id) for group_id in set(data.group_ids))
            await session.execute(delete(ApiAccessToken).where(ApiAccessToken.client_id == client.id))
        return await client_out(session, client)


@router.post("/clients/{client_id}/rotate", dependencies=[Depends(require_csrf)])
async def rotate_client(client_id: str, request: Request) -> dict:
    key = secrets.token_urlsafe(48)
    async with request.app.state.db.sessions() as session:
        async with session.begin():
            client = await session.get(ApiClient, client_id)
            if client is None:
                raise AppError(404, "client_not_found", "凭证不存在")
            client.key_hash = AuthService.token_hash(key)
            await session.execute(delete(ApiAccessToken).where(ApiAccessToken.client_id == client.id))
        result = await client_out(session, client)
    return {**result, "api_key": key}


@router.get("/logs", dependencies=[Depends(require_admin)])
async def access_logs(request: Request, page: int = Query(1, ge=1), page_size: int = Query(30, ge=1, le=100)) -> dict:
    settings = await get_api_settings(request.app.state.db.sessions)
    cutoff = utcnow() - timedelta(days=settings.log_retention_days)
    async with request.app.state.db.sessions() as session:
        stmt = select(ApiAccessLog).where(ApiAccessLog.created_at >= cutoff)
        total = await session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = (await session.scalars(stmt.order_by(ApiAccessLog.created_at.desc()).offset(
            (page - 1) * page_size).limit(page_size))).all()
    return {"items": [{"id": row.id, "client_name": row.client_name, "group_slug": row.group_slug,
                       "status_code": row.status_code, "duration_ms": row.duration_ms,
                       "created_at": as_utc(row.created_at)} for row in rows],
            "total": total, "page": page, "page_size": page_size}
