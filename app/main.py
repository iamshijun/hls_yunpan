"""主应用入口"""
import logging
from contextlib import asynccontextmanager
from typing import Optional
import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from config.settings import settings
from app.services.baiduyun_service import BaiduYunService
from app.services.cache_service import CacheService
from app.services.cloud_service import CloudMovieService
from app.services.hls_proxy_service import HLSProxyService, HLSProxyError
from app.services.fsid_store import create_fsid_store
from app.services.metadata_service import MetadataService
from app.services.token_policy import PlaybackAuthError, TokenPolicy
from app.services.token_pool import TokenPool
from app.routes import admin, catalog, cloud, health, hls, metadata
from app.utils.log_redaction import install as install_log_redaction

logger = logging.getLogger(__name__)

# httpx / httpcore 对应的 logger 名称
_HTTPX_LOGGERS = ("httpx", "httpcore")


def _configure_httpx_log(enabled: bool) -> None:
    """设置 httpx / httpcore 的日志级别。

    enabled=False（默认）：静默 httpx 请求日志，不打印请求URL。
    enabled=True：让 httpx/internal debug 日志正常输出（受 root logger 级别约束）。
    """
    level = logging.DEBUG if enabled else logging.WARNING
    for name in _HTTPX_LOGGERS:
        logging.getLogger(name).setLevel(level)


def _log_token_pool(pool: TokenPool) -> None:
    """启动时把 token 池的形状说清楚（只说数量与配置优先级，不打印 token）。"""
    if not len(pool):
        logger.warning("未配置任何 access_token（ACCESS_TOKEN / ACCESS_TOKENS 都为空），播放请求会失败")
        return
    if settings.access_token and pool.default_token and settings.access_token.strip() != pool.default_token:
        logger.warning("ACCESS_TOKEN 已被 ACCESS_TOKENS 覆盖，默认 token 取 ACCESS_TOKENS 的第一项")
    if len(pool) > 1:
        logger.info(f"token 池已启用：{len(pool)} 个账号，顺序即探测优先级")


def create_app(
    cache_dir: Optional[str] = None,
    docs_enabled: Optional[bool] = None,
) -> FastAPI:
    """创建并配置FastAPI应用实例

    Args:
        cache_dir: 缓存目录，默认使用 settings.cache_dir
        docs_enabled: 是否启用 API 文档，默认等于 settings.debug
    """
    if docs_enabled is None:
        docs_enabled = settings.debug

    # 配置日志（模块导入时即生效，兼容 uvicorn 命令行 / Vercel 启动方式）
    logging.basicConfig(
        level=logging.INFO if not settings.debug else logging.DEBUG,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )

    # 显式控制 httpx / httpcore 的日志级别，避免污染日志内容
    _configure_httpx_log(settings.httpx_log)

    # 凭证脱敏：httpx 会把含 access_token 的完整 URL 写进日志
    install_log_redaction()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        """应用生命周期管理"""
        logger.info("正在初始化服务...")
        pool = TokenPool(settings.token_pool)
        _log_token_pool(pool)
        yun_svc = BaiduYunService(access_token=pool.default_token)
        # 覆盖 token 的准入规则（默认 token + 白名单 + 池），两个服务共用一份
        token_policy = TokenPolicy(
            default_token=pool.default_token,
            allowed=settings.allowed_token_set,
            allow_any=settings.allow_any_access_token,
            trusted=frozenset(pool.tokens),
        )
        if settings.allow_any_access_token:
            logger.warning(
                "ALLOW_ANY_ACCESS_TOKEN 已开启：本服务接受任意 access_token，等于任意网盘账号的代理。"
                "请只在不对公网开放、且调用方可信的实例上使用。"
            )
        fsid_store = create_fsid_store(
            ttl=settings.cache_ttl,
            cache_enabled=settings.cache_enabled,
            cache_dir=cache_dir or settings.cache_dir,
            redis_url=settings.redis_url,
            redis_token=settings.redis_token,
        )
        cache_svc = CacheService(
            cache_dir=cache_dir or settings.cache_dir,
            ttl=settings.cache_ttl,
            enabled=settings.cache_enabled,
            fsid_store=fsid_store,
        )
        hls_svc = HLSProxyService(
            yun_service=yun_svc,
            cache_service=cache_svc,
            yun_path_prefix=settings.yun_path_prefix,
            cache_segments=settings.cache_segments,
            local_path=settings.local_path,
            token_policy=token_policy,
            token_pool=pool,
        )
        metadata_svc = MetadataService(
            yun_service=yun_svc,
            yun_path_prefix=settings.yun_path_prefix,
            local_path=settings.local_path,
            token_policy=token_policy,
            token_pool=pool,
        )
        cloud_svc = CloudMovieService(
            yun_service=yun_svc,
            yun_path_prefix=settings.yun_path_prefix,
            tokens=pool.tokens,
        )
        # 共享 httpx 客户端（给目录 API 代理等用），超时走 settings.catalog_timeout
        http_client = httpx.AsyncClient(timeout=settings.catalog_timeout, follow_redirects=True)
        # 将服务注入 app.state，路由通过 Depends(get_*_service) 获取
        app.state.hls_proxy_service = hls_svc
        app.state.metadata_service = metadata_svc
        app.state.cloud_service = cloud_svc
        app.state.http_client = http_client
        logger.info("服务初始化完成")
        yield
        await yun_svc.close()
        await cache_svc.close()
        await http_client.aclose()
        logger.info("服务已关闭")

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
    )

    # HLS 代理内部错误 → 500 JSON（traceback 已在服务内记录）
    @app.exception_handler(HLSProxyError)
    async def hls_proxy_error_handler(request: Request, exc: HLSProxyError):
        return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})

    # 凭证失效 → 401（覆盖 token）/ 5xx（默认 token）
    @app.exception_handler(PlaybackAuthError)
    async def playback_auth_error_handler(request: Request, exc: PlaybackAuthError):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    # CORS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 路由
    app.include_router(admin.router)
    app.include_router(catalog.router)
    app.include_router(cloud.router)
    app.include_router(health.router)
    app.include_router(hls.router)
    app.include_router(metadata.router)

    return app


# 标准应用实例（本地运行 / Vercel 共享同一实例）
app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.debug,
        log_level="info",
        timeout_keep_alive=30,
    )
