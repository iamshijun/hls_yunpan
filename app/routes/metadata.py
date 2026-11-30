"""Metadata 路由 - 提供 /metadata/{path}"""
import logging
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from ..services.metadata_service import MetadataService
from ..services.baiduyun_service import YunAPIError
from ..services.token_pool import ProbeFailed
from .token_gate import resolve_choice

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Metadata"])


def get_metadata_service(request: Request) -> MetadataService:
    """从应用状态获取 MetadataService（由 lifespan 注入）"""
    service = getattr(request.app.state, "metadata_service", None)
    if service is None:
        raise HTTPException(status_code=500, detail="服务未初始化")
    return service


@router.get("/metadata/{path:path}")
async def get_metadata(
    path: str,
    request: Request,
    metadata_service: MetadataService = Depends(get_metadata_service),
):
    """读取 {path}/metadata.txt 并返回解析后的 JSON。

    文件不存在时返回 404（无 metadata 是合法场景，前端据此静默不显示面板）。
    凭证规则与 /hls 一致：播放链接上的 ?access_token= 决定用哪个账号查。
    """
    choice = resolve_choice(metadata_service, request)
    try:
        data = await metadata_service.get_metadata(path, choice)
    except (YunAPIError, httpx.HTTPError, ProbeFailed) as e:
        # 上游 API 失败不是「没有 metadata」——返回 502，避免前端误以为文件不存在。
        # 异常文本可能带含 token 的 URL，只进日志（已脱敏），不进响应体。
        logger.warning(f"metadata 上游错误 [{path}]: {e}")
        raise HTTPException(status_code=502, detail="网盘服务不可用")
    if data is None:
        raise HTTPException(status_code=404, detail="metadata not found")
    return data
