from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.paths import safe_relative
from app.db.models import AppSetting
from app.schemas.api import AppSettingsSchema, SettingsOut


IMMEDIATE_FIELDS = ["history_sync_enabled", "realtime_enabled", "reconcile_interval_minutes", "log_level", "task_concurrency_limit",
                    "media_save_directory", "export_directory", "proxy_url"]
NEXT_TASK_FIELDS = ["history_batch_size", "history_batch_interval_seconds", "media_download_enabled", "media_auto_download_enabled", "media_auto_download_interval_seconds", "default_export_format", "auto_export_enabled"]
RESTART_FIELDS = ["startup_reconcile"]


class SettingsService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], settings: Settings | None = None):
        self.sessions = sessions
        self.settings = settings

    async def get(self) -> SettingsOut:
        async with self.sessions() as session:
            rows = (await session.scalars(select(AppSetting))).all()
        values = {row.key: row.value for row in rows if row.key in AppSettingsSchema.model_fields}
        return SettingsOut(values=AppSettingsSchema.model_validate(values), immediate_fields=IMMEDIATE_FIELDS, next_task_fields=NEXT_TASK_FIELDS, restart_fields=RESTART_FIELDS)

    async def put(self, values: AppSettingsSchema) -> SettingsOut:
        safe_relative(values.media_save_directory)
        safe_relative(values.export_directory)
        async with self.sessions() as session:
            async with session.begin():
                for key, value in values.model_dump().items():
                    row = await session.get(AppSetting, key)
                    if row is None:
                        session.add(AppSetting(key=key, value=value))
                    else:
                        row.value = value
        return SettingsOut(values=values, immediate_fields=IMMEDIATE_FIELDS, next_task_fields=NEXT_TASK_FIELDS, restart_fields=RESTART_FIELDS)

    async def effective_proxy(self) -> tuple[str | None, str]:
        """返回当前生效的代理地址及来源。

        系统设置中填写了代理时优先使用；留空时回退到 .env 的 TG_PROXY_URL；
        都没有时返回 (None, "none") 表示直连。
        """
        values = (await self.get()).values
        if values.proxy_url:
            return values.proxy_url, "settings"
        env_proxy = self.settings.tg_proxy_url if self.settings is not None else None
        if env_proxy:
            return env_proxy, "env"
        return None, "none"

