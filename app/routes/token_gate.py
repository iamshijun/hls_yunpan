"""播放相关路由的凭证闸门 —— 把 TokenRejected 翻成 401。

`/hls` 与 `/metadata` 必须对同一个 access_token 问出同一个答案，
所以 401 的判定和文案只在这里定义。
"""
from fastapi import HTTPException, Request

from ..services.token_policy import TokenChoice, TokenRejected


def resolve_choice(service, request: Request) -> TokenChoice:
    """从查询参数解析本次请求的凭证选择；非白名单 token → 401。"""
    try:
        return service.resolve_token(request.query_params.get("access_token"))
    except TokenRejected as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
