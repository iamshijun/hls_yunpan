"""HLS路由 - 处理HLS相关的HTTP请求"""
from fastapi import APIRouter, Request, HTTPException, Depends
import logging

from ..services.hls_proxy_service import HLSProxyService
from ..utils.paths import HLS_URL_PREFIX
from .token_gate import resolve_choice

logger = logging.getLogger(__name__)

router = APIRouter(prefix=HLS_URL_PREFIX, tags=["HLS"])

def get_hls_service(request: Request) -> HLSProxyService:
    """从应用状态获取 HLS 代理服务实例（由 lifespan 注入）"""
    service = getattr(request.app.state, "hls_proxy_service", None)
    if service is None:
        raise HTTPException(status_code=500, detail="服务未初始化")
    return service

@router.get("/{path:path}")
async def hls_proxy(
    path: str,
    request: Request,
    hls_proxy_service: HLSProxyService = Depends(get_hls_service),
):
    """
    HLS代理接口

    处理m3u8播放列表和分片文件的请求

    Args:
        path: 文件路径
        request: FastAPI请求对象
        hls_proxy_service: HLS代理服务（依赖注入）

    Returns:
        文件内容
    """
    # 构建完整路径
    request_path = f"{HLS_URL_PREFIX}/{path}"

    # 凭证：播放链接上的 ?access_token=，缺省用配置里的默认 token
    choice = resolve_choice(hls_proxy_service, request)

    # 判断文件类型
    if path.endswith('.m3u8'):
        return await hls_proxy_service.handle_m3u8_request(request_path, choice)
    elif path.endswith('.ts'):
        return await hls_proxy_service.handle_chunk_request(request_path, choice)
    else:
        # 根据Content-Type判断
        accept_header = request.headers.get('accept', '')
        if 'm3u8' in accept_header or 'mpegurl' in accept_header:
            return await hls_proxy_service.handle_m3u8_request(request_path, choice)
        else:
            return await hls_proxy_service.handle_chunk_request(request_path, choice)
