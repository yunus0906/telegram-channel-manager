import asyncio
import logging
import sys
import time
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import auth, channels, dashboard, exports, messages, public_admin, public_read, settings as settings_api, tasks, telegram
from app.core.auth import AuthService, RateLimiter
from app.core.config import Settings, get_settings
from app.core.errors import AppError, app_error_handler
from app.core.logging import configure_logging, set_log_level
from app.db.session import Database
from app.schemas.api import Health
from app.services.export_service import ExportService
from app.services.media_service import MediaService
from app.services.message_store import MessageStore
from app.services.settings_service import SettingsService
from app.services.tasks import TaskService
from app.telegram.client import TelegramManager
from app.websocket.hub import EventHub
from app.workers.runner import TaskRunner


logger = logging.getLogger(__name__)


def _startup_failure_message(stage: str, exc: Exception, settings: Settings) -> str:
    guidance = {
        "database migration/connection": "检查 MySQL 服务、MYSQL_* 连接配置、目标库及迁移权限。",
        "application settings": "检查数据库 app_settings 表及当前配置。",
        "background task runner": "检查数据库连接和后台任务配置。",
    }.get(stage, "检查后端启动配置。")
    detail = ""
    if stage == "database migration/connection":
        original = getattr(exc, "orig", None)
        if original is not None:
            detail = str(original)
            secrets_to_redact = (
                settings.admin_password_hash,
                settings.session_secret,
                settings.tg_api_hash or "",
                settings.mysql_password.get_secret_value(),
            )
            for secret in secrets_to_redact:
                if secret:
                    detail = detail.replace(secret, "[REDACTED]")
    suffix = f" 驱动错误：{detail}。" if detail else ""
    stage_name = {
        "database migration/connection": "数据库迁移/连接阶段",
        "application settings": "应用设置读取阶段",
        "background task runner": "后台任务启动阶段",
    }.get(stage, stage)
    return f"后端启动失败 [startup_stage={stage}]，阶段：{stage_name}，异常：{type(exc).__name__}。{suffix}{guidance}"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    if not settings.admin_password_hash or len(settings.session_secret) < 16:
        raise RuntimeError("必须配置 ADMIN_PASSWORD_HASH 和至少 16 字符的 SESSION_SECRET")
    if settings.host not in {"127.0.0.1", "localhost", "::1"} and not settings.cookie_secure:
        raise RuntimeError("非本机监听必须启用 COOKIE_SECURE 并使用 HTTPS 反向代理")

    log_file = configure_logging(settings)

    db = Database(settings)
    hub = EventHub()
    telegram_manager = TelegramManager(settings)
    store = MessageStore(db.sessions)
    task_service = TaskService(db.sessions)
    app_settings = SettingsService(db.sessions)
    export_service = ExportService(settings, db.sessions, app_settings)
    media_service = MediaService(settings, db.sessions, app_settings, telegram_manager, hub)
    runner = TaskRunner(db.sessions, telegram_manager, store, task_service, export_service, media_service, app_settings, hub)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        startup_stage = "database migration/connection"
        runner_started = False
        try:
            await asyncio.to_thread(db.migrate)
            startup_stage = "application settings"
            set_log_level((await app_settings.get()).values.log_level)
            startup_stage = "background task runner"
            await runner.start()
            runner_started = True
        except Exception as exc:
            startup_error = _startup_failure_message(startup_stage, exc, settings)
            print(startup_error, file=sys.stderr, flush=True)
            logger.error(startup_error)
            if runner_started:
                try:
                    await runner.stop()
                except Exception as cleanup_exc:
                    logger.error("Backend startup cleanup failed (%s)", type(cleanup_exc).__name__)
            await db.close()
            raise
        try:
            yield
        finally:
            await runner.stop()
            await db.close()

    app = FastAPI(title="Telegram Channel Manager", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.log_file = str(log_file) if log_file else "文件日志不可用，仅输出控制台日志"
    app.state.db = db
    app.state.hub = hub
    app.state.telegram = telegram_manager
    app.state.store = store
    app.state.tasks = task_service
    app.state.app_settings = app_settings
    app.state.exports = export_service
    app.state.media = media_service
    app.state.runner = runner
    app.state.auth = AuthService(settings, db.sessions)
    app.state.limiter = RateLimiter()
    app.add_middleware(CORSMiddleware, allow_origins=list(settings.allowed_origins), allow_credentials=True,
                       allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Content-Type", "X-CSRF-Token"])

    @app.middleware("http")
    async def origin_guard(request: Request, call_next):
        origin = request.headers.get("origin")
        if request.method == "OPTIONS" and request.url.path.startswith("/api/v1/public/"):
            from app.db.models import ApiClient, ApiClientGroup, ApiGroup
            from sqlalchemy import select
            slug = request.url.path.removeprefix("/api/v1/public/").split("/", 1)[0]
            if origin and slug != "tokens":
                async with db.sessions() as session:
                    group = await session.scalar(select(ApiGroup).where(ApiGroup.slug == slug, ApiGroup.enabled.is_(True)))
                    clients = (await session.scalars(select(ApiClient).join(ApiClientGroup, ApiClientGroup.client_id == ApiClient.id).where(
                        ApiClient.enabled.is_(True), ApiClientGroup.group_id == group.id))).all() if group else []
                    from app.services.publication import get_api_settings
                    if any(origin in client.allowed_origins for client in clients) and (await get_api_settings(db.sessions)).enabled:
                        return JSONResponse({}, headers={"Access-Control-Allow-Origin": origin, "Access-Control-Allow-Methods": "GET, OPTIONS", "Access-Control-Allow-Headers": "Authorization", "Access-Control-Max-Age": "600", "Vary": "Origin"})
            return JSONResponse(status_code=403, content={"error": {"code": "origin_forbidden", "message": "网页来源无权访问"}})
        if request.url.path.startswith("/api/v1/public/"):
            from app.db.models import ApiAccessLog, ApiAccessToken, utcnow
            from sqlalchemy import delete
            from app.services.publication import get_api_settings
            started = time.monotonic()
            result = await call_next(request)
            result.headers["Cache-Control"] = "no-store"
            result.headers["X-Content-Type-Options"] = "nosniff"
            client = getattr(request.state, "public_client", None)
            slug = request.url.path.removeprefix("/api/v1/public/").split("/", 1)[0]
            if origin and slug != "tokens" and "access-control-allow-origin" not in result.headers:
                from app.db.models import ApiClient, ApiClientGroup, ApiGroup
                from sqlalchemy import select
                async with db.sessions() as session:
                    group = await session.scalar(select(ApiGroup).where(ApiGroup.slug == slug, ApiGroup.enabled.is_(True)))
                    if group:
                        clients = (await session.scalars(select(ApiClient).join(
                            ApiClientGroup, ApiClientGroup.client_id == ApiClient.id).where(
                                ApiClient.enabled.is_(True), ApiClientGroup.group_id == group.id))).all()
                        if any(origin in candidate.allowed_origins for candidate in clients):
                            result.headers["Access-Control-Allow-Origin"] = origin
                            result.headers["Vary"] = "Origin"
            async with db.sessions() as session:
                session.add(ApiAccessLog(client_id=client.id if client else None,
                                         client_name=client.name if client else "未识别",
                                         group_slug=None if slug == "tokens" else slug,
                                         status_code=result.status_code,
                                         duration_ms=int((time.monotonic() - started) * 1000)))
                api_settings = await get_api_settings(db.sessions)
                if not hasattr(app.state, "api_log_cleanup_at") or app.state.api_log_cleanup_at < time.monotonic():
                    await session.execute(delete(ApiAccessLog).where(ApiAccessLog.created_at < utcnow() - timedelta(days=api_settings.log_retention_days)))
                    await session.execute(delete(ApiAccessToken).where(ApiAccessToken.expires_at < utcnow()))
                    app.state.api_log_cleanup_at = time.monotonic() + 3600
                await session.commit()
            return result
        if request.method not in {"GET", "HEAD", "OPTIONS"} and origin and origin not in settings.allowed_origins:
            return JSONResponse(status_code=403, content={"error": {"code": "origin_forbidden", "message": "请求来源不被允许"}})
        return await call_next(request)

    app.add_exception_handler(AppError, app_error_handler)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, _exc: RequestValidationError):
        return JSONResponse(status_code=422, content={"error": {"code": "validation_error", "message": "请求参数无效"}})

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, exc: HTTPException):
        return JSONResponse(status_code=exc.status_code, content={"error": {"code": "http_error", "message": str(exc.detail)}})

    @app.exception_handler(Exception)
    async def unexpected_error(_request: Request, exc: Exception):
        logger.error("请求处理失败: %s", type(exc).__name__, exc_info=True)
        return JSONResponse(status_code=500, content={"error": {"code": "internal_error", "message": "服务器处理请求失败"}})

    @app.get("/api/v1/health", response_model=Health)
    async def health() -> Health:
        return Health()

    for router in (auth.router, telegram.router, channels.router, messages.router, tasks.router,
                   exports.router, settings_api.router, dashboard.router, public_admin.router, public_read.router):
        app.include_router(router, prefix="/api/v1")

    @app.websocket("/api/v1/ws")
    async def websocket_endpoint(socket: WebSocket):
        origin = socket.headers.get("origin")
        if origin and origin not in settings.allowed_origins:
            await socket.close(code=4403)
            return
        if not await app.state.auth.valid(socket.cookies.get("tcm_session")):
            await socket.close(code=4401)
            return
        await socket.accept()
        try:
            await hub.serve(socket)
        except (WebSocketDisconnect, RuntimeError):
            pass

    return app
