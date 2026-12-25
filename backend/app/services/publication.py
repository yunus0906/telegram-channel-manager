import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.errors import AppError
from app.db.models import AppSetting, ApiItem, ApiItemGroup, MediaFile, Message, as_utc
from app.schemas.public_api import PublicApiSettings


def fingerprint(message: Message) -> str:
    source = json.dumps([message.text, message.media_type, as_utc(message.edit_date).isoformat() if message.edit_date else None],
                        ensure_ascii=False)
    return hashlib.sha256(source.encode()).hexdigest()


def content_type(media_type: str | None) -> str:
    if media_type is None:
        return "text"
    if media_type == "photo":
        return "image"
    if media_type in {"video", "document"}:
        return media_type
    raise AppError(422, "unsupported_media_type", "该媒体类型暂不支持发布")


def item_out(item: ApiItem, group_ids: list[int], *, public: bool = False) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": item.id, "title": item.title, "summary": item.summary, "text": item.text,
        "tags": item.tags, "links": item.links, "content_time": as_utc(item.content_time),
        "type": item.content_type,
        "media": ({"filename": item.media_name, "mime_type": item.media_mime, "size_bytes": item.media_size,
                   "download_path": None} if item.media_checksum else None),
    }
    if not public:
        payload.update(group_ids=group_ids, source_message_id=item.source_message_id,
                       created_at=as_utc(item.created_at), updated_at=as_utc(item.updated_at))
    return payload


async def item_group_ids(session: AsyncSession, item_id: str) -> list[int]:
    return list((await session.scalars(select(ApiItemGroup.group_id).where(ApiItemGroup.item_id == item_id))).all())


async def media_by_message_ids(session: AsyncSession, channel_id: int, message_ids: list[int]) -> dict[int, MediaFile]:
    if not message_ids:
        return {}
    rows = (await session.scalars(select(MediaFile).where(
        MediaFile.channel_id == channel_id,
        MediaFile.telegram_message_id.in_(message_ids),
        MediaFile.status == "completed",
    ))).all()
    return {media.telegram_message_id: media for media in rows}


async def get_api_settings(sessions: async_sessionmaker[AsyncSession]) -> PublicApiSettings:
    async with sessions() as session:
        row = await session.get(AppSetting, "public_api")
    return PublicApiSettings.model_validate(row.value if row else {})


async def put_api_settings(sessions: async_sessionmaker[AsyncSession], values: PublicApiSettings) -> PublicApiSettings:
    async with sessions() as session:
        row = await session.get(AppSetting, "public_api")
        if row is None:
            session.add(AppSetting(key="public_api", value=values.model_dump()))
        else:
            row.value = values.model_dump()
        await session.commit()
    return values
