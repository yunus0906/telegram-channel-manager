import time

from fastapi import APIRouter, Depends, Request

from app.api.deps import require_admin, require_csrf
from app.core.errors import AppError
from app.core.logging import set_log_level
from app.schemas.api import AppSettingsSchema, ProxyStatus, SettingsOut
from app.services.proxy_service import check_proxy


router = APIRouter(prefix="/settings", tags=["settings"])
PROXY_STATUS_CACHE_SECONDS = 10.0


def with_meta(request: Request, result: SettingsOut) -> SettingsOut:
    return result.model_copy(update={
        "log_file": request.app.state.log_file,
        "env_proxy_url": request.app.state.settings.tg_proxy_url,
    })


@router.get("", response_model=SettingsOut, dependencies=[Depends(require_admin)])
async def get_settings(request: Request) -> SettingsOut:
    return with_meta(request, await request.app.state.app_settings.get())


@router.put("", response_model=SettingsOut, dependencies=[Depends(require_csrf)])
async def put_settings(data: AppSettingsSchema, request: Request) -> SettingsOut:
    try:
        result = await request.app.state.app_settings.put(data)
    except ValueError as exc:
        raise AppError(422, "invalid_directory", "目录必须是数据根目录内的安全相对路径") from exc
    set_log_level(data.log_level)
    await request.app.state.telegram.apply_proxy_change()
    return with_meta(request, result)


@router.get("/proxy-status", response_model=ProxyStatus, dependencies=[Depends(require_admin)])
async def proxy_status(request: Request) -> ProxyStatus:
    proxy_url, source = await request.app.state.app_settings.effective_proxy()
    cache = getattr(request.app.state, "proxy_status_cache", None)
    now = time.monotonic()
    if (cache and cache["proxy_url"] == proxy_url and cache["source"] == source
            and now - cache["at"] < PROXY_STATUS_CACHE_SECONDS):
        return cache["status"]
    result = await check_proxy(proxy_url, source)
    request.app.state.proxy_status_cache = {"proxy_url": proxy_url, "source": source, "at": now, "status": result}
    return result
