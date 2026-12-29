"""云盘维度的影片目录接口（只读，给 movie_web 的 cloud.html 用）。

`/cloud/tokens` 给出可选的账号位置标签（token#1、token#2…），`/cloud/movies`
用 `?token=<序号>` 选择账号（省略 = 默认第 1 个）。浏览走百度 list 服务端分页，
搜索走百度 search；详情与播放地址不跟账号选择走。
"""
import logging

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from ..services.baiduyun_service import YunAPIError, YunAuthError, YunNotFoundError
from ..services.cloud_service import (
    CloudMovieService,
    DEFAULT_SIZE,
    parse_token_index,
    token_label,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/cloud", tags=["Cloud"])


def get_cloud_service(request: Request) -> CloudMovieService:
    """从应用状态获取 CloudMovieService（由 lifespan 注入）"""
    service = getattr(request.app.state, "cloud_service", None)
    if service is None:
        raise HTTPException(status_code=500, detail="服务未初始化")
    return service


@router.get("/tokens")
async def list_tokens(
    cloud_service: CloudMovieService = Depends(get_cloud_service),
):
    """可选的云盘账号列表：只有序号与匿名标签，不含真实 token。"""
    return cloud_service.token_catalog()


@router.get("/movies")
async def list_movies(
    page: int = 1,
    size: int = DEFAULT_SIZE,
    sort: str = "time",
    order: str = "",
    q: str = "",
    token: str = "",
    cloud_service: CloudMovieService = Depends(get_cloud_service),
):
    """网盘根目录的一级目录分页列表 / 搜索（目录名即番号）。"""
    if not cloud_service.has_token:
        raise HTTPException(status_code=503, detail="未配置网盘 access_token")
    try:
        token_index = parse_token_index(token, cloud_service.token_count)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    try:
        return await cloud_service.list_page(
            page=page, size=size, sort=sort, order=order, q=q, token_index=token_index)
    except YunAuthError as e:
        logger.warning("云盘列表凭证错误: %s", e)
        raise HTTPException(
            status_code=502,
            detail=f"{token_label(token_index)} 凭证无效或已过期",
        )
    except YunNotFoundError as e:
        logger.warning("云盘列表目录不存在: %s", e)
        raise HTTPException(status_code=404, detail="网盘目录不存在")
    except (YunAPIError, httpx.HTTPError) as e:
        logger.warning("云盘列表上游错误: %s", e)
        raise HTTPException(status_code=502, detail="网盘服务不可用")


@router.get("/movies/{fan_code}")
async def get_movie(
    fan_code: str,
    cloud_service: CloudMovieService = Depends(get_cloud_service),
):
    """孤儿目录的兜底详情：番号 + 服务端拼好的 playback_url。"""
    try:
        return await cloud_service.detail(fan_code)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
