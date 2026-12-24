from datetime import datetime, timezone
from types import SimpleNamespace
import asyncio

import pytest
from sqlalchemy import func, select
from telethon.errors import FloodWaitError

from app.core.config import Settings
from app.db.models import AppSetting, Base, Channel, MediaFile, Message, SyncTask
from app.schemas.api import AppSettingsSchema
from app.db.session import Database
from app.services.export_service import ExportService
from app.services.media_service import MediaService
from app.services.message_store import MessageStore
from app.services.settings_service import SettingsService
from app.services.tasks import TaskService
from app.websocket.hub import EventHub
from app.workers.runner import TaskRunner


def telegram_message(message_id: int):
    return SimpleNamespace(id=message_id, date=datetime.now(timezone.utc), edit_date=None, message=f"message {message_id}",
                           views=None, forwards=None, reply_to_msg_id=None, photo=None, video=None, document=None)


class FakeClient:
    def __init__(self, fail_once: bool = False):
        self.fail_once = fail_once
        self.calls = 0

    async def iter_messages(self, _entity, *, limit: int, offset_id: int):
        self.calls += 1
        if self.fail_once and self.calls == 1:
            raise FloodWaitError(None, 1)
        for message_id in (4, 3, 2, 1):
            if not offset_id or message_id < offset_id:
                yield telegram_message(message_id)


class FakeTelegram:
    def __init__(self, client):
        self.client = client

    async def require_authorized(self):
        return self.client

    async def entity(self, _chat_id):
        return object()


@pytest.mark.asyncio
@pytest.mark.parametrize("cursor,expected,fail_once", [(3, 2, False), (None, 4, True)])
async def test_history_resumes_from_cursor_and_obeys_flood_wait(tmp_path, cursor, expected, fail_once):
    settings = Settings(data_root=tmp_path, database_url=f"sqlite+aiosqlite:///{(tmp_path / 'runner.db').as_posix()}")
    db = Database(settings)
    async with db.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with db.sessions() as session:
        channel = Channel(telegram_chat_id=-1001, title="测试", access_type="private")
        session.add(channel)
        await session.flush()
        session.add(SyncTask(id="history-task", channel_id=channel.id, task_type="history", status="running",
                             cursor_message_id=cursor, processed_count=2 if cursor else 0, options={}))
        await session.commit()
    client = FakeClient(fail_once)
    telegram = FakeTelegram(client)
    app_settings = SettingsService(db.sessions)
    hub = EventHub()
    runner = TaskRunner(db.sessions, telegram, MessageStore(db.sessions), TaskService(db.sessions),
                        ExportService(settings, db.sessions, app_settings),
                        MediaService(settings, db.sessions, app_settings, telegram, hub), app_settings, hub)
    await runner._run_history("history-task")
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Message)) == expected
        task = await session.get(SyncTask, "history-task")
        assert task.cursor_message_id == 1
        assert task.processed_count == 4
    assert client.calls == (2 if fail_once else 1)
    await db.close()


@pytest.mark.asyncio
async def test_repeated_flood_wait_has_retry_limit(tmp_path, monkeypatch):
    async def no_wait(_seconds):
        return None
    monkeypatch.setattr(asyncio, "sleep", no_wait)
    settings = Settings(data_root=tmp_path, database_url=f"sqlite+aiosqlite:///{(tmp_path / 'flood.db').as_posix()}")
    db = Database(settings)
    async with db.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with db.sessions() as session:
        channel = Channel(telegram_chat_id=-1001, title="测试", access_type="private")
        session.add(channel)
        await session.flush()
        session.add(SyncTask(id="flood-task", channel_id=channel.id, task_type="history", status="running", options={}))
        await session.commit()

    class FloodingClient:
        calls = 0
        async def iter_messages(self, _entity, *, limit: int, offset_id: int):
            self.calls += 1
            if self.calls > 7:
                raise RuntimeError("retry was unbounded")
            raise FloodWaitError(None, 1)
            yield  # pragma: no cover

    client = FloodingClient()
    telegram = FakeTelegram(client)
    app_settings = SettingsService(db.sessions)
    hub = EventHub()
    runner = TaskRunner(db.sessions, telegram, MessageStore(db.sessions), TaskService(db.sessions),
                        ExportService(settings, db.sessions, app_settings),
                        MediaService(settings, db.sessions, app_settings, telegram, hub), app_settings, hub)
    with pytest.raises(FloodWaitError):
        await runner._run_history("flood-task")
    assert client.calls == 6
    await db.close()


def test_media_auto_download_interval_must_be_at_least_five_seconds():
    assert AppSettingsSchema().media_auto_download_interval_seconds == 30
    with pytest.raises(ValueError):
        AppSettingsSchema(media_auto_download_interval_seconds=4)


@pytest.mark.asyncio
async def test_auto_media_queue_only_includes_new_supported_media_once(tmp_path):
    settings = Settings(data_root=tmp_path, database_url=f"sqlite+aiosqlite:///{(tmp_path / 'auto-media.db').as_posix()}")
    db = Database(settings)
    async with db.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with db.sessions() as session:
        channel = Channel(telegram_chat_id=-1001, title="测试", access_type="private")
        session.add(channel)
        await session.flush()
        channel_id = channel.id
        session.add(AppSetting(key="media_download_enabled", value=True))
        session.add(AppSetting(key="media_auto_download_enabled", value=True))
        await session.commit()

    candidates = [telegram_message(message_id) for message_id in (1, 2, 3, 4)]
    candidates[0].photo = object()
    candidates[1].video = object()
    candidates[2].document = object()
    store = MessageStore(db.sessions)
    await store.save_batch(channel_id, candidates, auto_media=True)
    await store.save_batch(channel_id, candidates, auto_media=True)

    async with db.sessions() as session:
        rows = (await session.scalars(select(SyncTask).where(SyncTask.task_type == "media"))).all()
    assert sorted(row.options["message_id"] for row in rows) == ["1", "2", "3"]
    assert all(row.options["auto"] is True for row in rows)
    existing, created = await TaskService(db.sessions).create("media", channel_id, {"message_id": "1"})
    assert not created
    assert existing.options["auto"] is True
    await db.close()


@pytest.mark.asyncio
async def test_auto_media_does_not_backfill_existing_messages(tmp_path):
    settings = Settings(data_root=tmp_path, database_url=f"sqlite+aiosqlite:///{(tmp_path / 'no-backfill.db').as_posix()}")
    db = Database(settings)
    async with db.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with db.sessions() as session:
        channel = Channel(telegram_chat_id=-1001, title="测试", access_type="private")
        session.add(channel)
        await session.commit()
        channel_id = channel.id
    message = telegram_message(1)
    message.photo = object()
    store = MessageStore(db.sessions)
    await store.save_batch(channel_id, [message])
    await store.save_batch(channel_id, [message], auto_media=True)
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(SyncTask)) == 0
    await db.close()


@pytest.mark.asyncio
async def test_auto_media_skips_already_completed_media(tmp_path):
    settings = Settings(data_root=tmp_path, database_url=f"sqlite+aiosqlite:///{(tmp_path / 'completed-media.db').as_posix()}")
    db = Database(settings)
    async with db.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with db.sessions() as session:
        channel = Channel(telegram_chat_id=-1001, title="测试", access_type="private")
        session.add(channel)
        await session.flush()
        channel_id = channel.id
        session.add(MediaFile(channel_id=channel_id, telegram_message_id=1, status="completed"))
        await session.commit()
    message = telegram_message(1)
    message.photo = object()
    await MessageStore(db.sessions).save_batch(channel_id, [message], auto_media=True)
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(SyncTask)) == 0
    await db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled,expected", [(False, 0), (True, 1)])
async def test_history_queues_media_only_when_auto_download_enabled(tmp_path, enabled, expected):
    settings = Settings(data_root=tmp_path, database_url=f"sqlite+aiosqlite:///{(tmp_path / 'history-media.db').as_posix()}")
    db = Database(settings)
    async with db.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with db.sessions() as session:
        channel = Channel(telegram_chat_id=-1001, title="测试", access_type="private")
        session.add(channel)
        await session.flush()
        session.add(SyncTask(id="history-media", channel_id=channel.id, task_type="history", status="running", options={}))
        session.add(AppSetting(key="media_auto_download_enabled", value=enabled))
        await session.commit()

    class MediaClient(FakeClient):
        async def iter_messages(self, entity, *, limit, offset_id):
            async for message in super().iter_messages(entity, limit=limit, offset_id=offset_id):
                if message.id == 4:
                    message.photo = object()
                yield message

    telegram = FakeTelegram(MediaClient())
    app_settings = SettingsService(db.sessions)
    hub = EventHub()
    runner = TaskRunner(db.sessions, telegram, MessageStore(db.sessions), TaskService(db.sessions),
                        ExportService(settings, db.sessions, app_settings),
                        MediaService(settings, db.sessions, app_settings, telegram, hub), app_settings, hub)
    await runner._run_history("history-media")
    async with db.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(SyncTask).where(SyncTask.task_type == "media")) == expected
    await db.close()


@pytest.mark.asyncio
async def test_media_flood_wait_retries_without_failing_task(tmp_path, monkeypatch):
    settings = Settings(data_root=tmp_path, database_url=f"sqlite+aiosqlite:///{(tmp_path / 'media-flood.db').as_posix()}")
    db = Database(settings)
    async with db.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with db.sessions() as session:
        channel = Channel(telegram_chat_id=-1001, title="测试", access_type="private")
        session.add(channel)
        await session.flush()
        session.add(SyncTask(id="media-flood", channel_id=channel.id, task_type="media", status="running",
                             options={"message_id": "1", "auto": True}))
        await session.commit()

    telegram = FakeTelegram(FakeClient())
    app_settings = SettingsService(db.sessions)
    hub = EventHub()
    runner = TaskRunner(db.sessions, telegram, MessageStore(db.sessions), TaskService(db.sessions),
                        ExportService(settings, db.sessions, app_settings),
                        MediaService(settings, db.sessions, app_settings, telegram, hub), app_settings, hub)
    attempts = 0
    class FakeMedia:
        async def set_status(self, *_args):
            return None
        async def download(self, _channel, _message_id):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise FloodWaitError(None, 7)

    runner.media = FakeMedia()
    sleeps: list[float] = []
    async def record_sleep(seconds):
        sleeps.append(seconds)
    monkeypatch.setattr(asyncio, "sleep", record_sleep)
    await runner._run_media("media-flood")
    async with db.sessions() as session:
        task = await session.get(SyncTask, "media-flood")
        assert task.retry_count == 1
        assert task.status == "running"
        assert task.processed_count == 1
    assert attempts == 2
    assert any(seconds >= 7 for seconds in sleeps)
    await db.close()


@pytest.mark.asyncio
async def test_media_downloads_are_serialized_with_configured_spacing(tmp_path, monkeypatch):
    settings = Settings(data_root=tmp_path, database_url=f"sqlite+aiosqlite:///{(tmp_path / 'media-spacing.db').as_posix()}")
    db = Database(settings)
    async with db.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with db.sessions() as session:
        channel = Channel(telegram_chat_id=-1001, title="测试", access_type="private")
        session.add(channel)
        await session.flush()
        channel_id = channel.id
        for message_id in (1, 2):
            session.add(SyncTask(id=f"media-{message_id}", channel_id=channel_id, task_type="media", status="running",
                                 options={"message_id": message_id, "auto": True}))
        session.add(AppSetting(key="media_auto_download_interval_seconds", value=5))
        await session.commit()

    app_settings = SettingsService(db.sessions)
    runner = TaskRunner(db.sessions, FakeTelegram(FakeClient()), MessageStore(db.sessions), TaskService(db.sessions),
                        ExportService(settings, db.sessions, app_settings),
                        MediaService(settings, db.sessions, app_settings, FakeTelegram(FakeClient()), EventHub()),
                        app_settings, EventHub())
    clock = [100.0]
    starts: list[float] = []
    monkeypatch.setattr("app.workers.runner.time.monotonic", lambda: clock[0])

    class FakeMedia:
        async def set_status(self, *_args):
            return None
        async def download(self, _channel, _message_id):
            starts.append(clock[0])
            clock[0] += 10

    runner.media = FakeMedia()
    sleeps: list[float] = []
    real_sleep = asyncio.sleep
    async def record_sleep(seconds):
        sleeps.append(seconds)
        clock[0] += seconds
        await real_sleep(0)
    monkeypatch.setattr(asyncio, "sleep", record_sleep)
    await asyncio.gather(runner._run_media("media-1"), runner._run_media("media-2"))

    assert starts == [100, 115]
    assert any(seconds >= 5 for seconds in sleeps)
    await db.close()
