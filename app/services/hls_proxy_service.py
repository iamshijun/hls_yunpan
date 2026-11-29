"""HLS代理服务 - 负责HLS请求的代理和转换"""
from dataclasses import dataclass
from fastapi import Response
from fastapi.responses import StreamingResponse
import logging
from collections import OrderedDict
from typing import Optional

from .baiduyun_service import BaiduYunService, YunAuthError
from .cache_service import CacheService
from .segment_source import SegmentSource, LocalSource, YunSource, BytesBody
from .token_policy import DEFAULT_CHOICE, TokenChoice, TokenPolicy, resolve_for_request
from ..utils.m3u8_parser import rewrite_m3u8
from ..utils.paths import is_local_mode

logger = logging.getLogger(__name__)

# 覆盖 token 的内容源缓存上限。白名单模式下条目数本来就有限，但开放模式
# （ALLOW_ANY_ACCESS_TOKEN）下每个新 token 都会新建一条 —— 不设上限就是一个
# 可以被任意请求撑大的字典。驱逐的代价只是丢掉目录锁。
MAX_OVERRIDE_SOURCES = 32


class HLSProxyError(Exception):
    """HLS 代理内部错误，由 FastAPI 异常处理器转换为 HTTP 响应。"""


@dataclass(frozen=True)
class ServeOptions:
    """HLS 文件响应选项 - m3u8 与分片流程的差异点。

    rewrite=True 时（m3u8）需要整份内容做 URL 重写，故先缓冲成 bytes；
    否则直接 StreamingResponse 流式返回分片。
    """
    media_type: str
    cache_header: str
    rewrite: bool = False               # 是否需要重写 m3u8 中的 URL（隐式决定缓冲）
    access_token: Optional[str] = None  # 覆盖 token：重写时注入到每条 URI


class HLSProxyService:
    """HLS代理服务类

    通过组合 SegmentSource（本地 / 网盘）决定请求由谁服务，自身只负责
    流水线编排与 HTTP 响应构建。

    凭证有两个来源：配置里的默认 token（所有请求共用），以及播放链接上带来的
    覆盖 token（每个 token 一个独立的内容源，缓存按 token 作用域隔离）。
    """

    def __init__(
        self,
        yun_service: BaiduYunService,
        cache_service: CacheService,
        yun_path_prefix: str = "/apps/asitanokibou/movies",
        cache_segments: bool = False,
        local_path: str = "./local_hls",
        token_policy: Optional[TokenPolicy] = None,
    ):
        self.yun_service = yun_service
        self.cache_service = cache_service
        self.yun_path_prefix = yun_path_prefix
        self.cache_segments = cache_segments
        self.token_policy = token_policy or TokenPolicy()
        self.local_mode = is_local_mode(local_path)
        # 覆盖 token 的内容源按作用域缓存：YunSource 持有目录锁，
        # 每请求新建会让同目录的并发 list 失去去重。用 LRU 限制条目数
        self._override_sources: "OrderedDict[str, SegmentSource]" = OrderedDict()

        # 内容源：本地模式权威（缺失即404），否则使用网盘
        if self.local_mode:
            self.source: SegmentSource = LocalSource(local_path=local_path)
            logger.info(f"本地模式已启用，仅使用本地目录: {local_path}")
        else:
            self.source = YunSource(
                yun_service=yun_service,
                cache_service=cache_service,
                yun_path_prefix=yun_path_prefix,
                cache_segments=cache_segments,
            )
            logger.info(f"本地目录{local_path}不存在或不可访问，将使用网盘模式")

    def resolve_token(self, requested: Optional[str]) -> TokenChoice:
        """解析播放链接上的 access_token。白名单外抛 TokenRejected（→401）。"""
        return resolve_for_request(self.token_policy, self.local_mode, requested)

    def _source_for(self, choice: TokenChoice) -> SegmentSource:
        """按凭证选内容源：默认 token 用共享内容源，覆盖 token 用各自作用域的内容源。"""
        if not choice.is_override:
            return self.source

        source = self._override_sources.get(choice.scope)
        if source is not None:
            self._override_sources.move_to_end(choice.scope)
            return source

        source = YunSource(
            yun_service=self.yun_service.for_token(choice.token),
            cache_service=self.cache_service,
            yun_path_prefix=self.yun_path_prefix,
            cache_segments=self.cache_segments,
            scope=choice.scope,
        )
        self._override_sources[choice.scope] = source
        while len(self._override_sources) > MAX_OVERRIDE_SOURCES:
            self._override_sources.popitem(last=False)
        return source

    async def handle_m3u8_request(
        self, request_path: str, choice: Optional[TokenChoice] = None
    ) -> Response:
        """处理m3u8播放列表请求"""
        logger.info(f"处理m3u8请求: {request_path}")
        choice = choice or DEFAULT_CHOICE
        return await self._serve(
            request_path,
            ServeOptions(
                media_type="application/vnd.apple.mpegurl",
                # 带 token 的 playlist 不得被中间层缓存
                cache_header="private, no-store" if choice.is_override else "public, max-age=3600",
                rewrite=True,
                access_token=choice.token if choice.is_override else None,
            ),
            choice,
        )

    async def handle_chunk_request(
        self, request_path: str, choice: Optional[TokenChoice] = None
    ) -> Response:
        """处理分片文件请求"""
        logger.info(f"处理分片请求: {request_path}")
        cache_header = "public, max-age=86400" if self.cache_segments else "no-cache"
        return await self._serve(
            request_path,
            ServeOptions(
                media_type="video/mp2t",
                cache_header=cache_header,
            ),
            choice or DEFAULT_CHOICE,
        )

    async def _serve(
        self, request_path: str, options: ServeOptions, choice: TokenChoice
    ) -> Response:
        """流水线 - 用本次凭证对应的内容源解析请求，命中后构建 HTTP 响应。"""
        try:
            body = await self._source_for(choice).resolve(request_path)
            if body is not None:
                return await self._build_response(body, options)

            logger.error(f"未找到文件: {request_path}")
            return Response(
                status_code=404,
                content=f"File not found: {request_path}"
            )

        except YunAuthError as e:
            # 谁的凭证失效，决定这是用户问题还是运维问题
            logger.warning(f"凭证鉴权失败 [{request_path}]: errno={e.errno}")
            raise self.token_policy.auth_error(choice) from e

        except Exception as e:
            logger.error(f"处理HLS请求失败 [{request_path}]: {e}", exc_info=True)
            raise HLSProxyError(f"Error: {str(e)}") from e

    async def _build_response(
        self, body: BytesBody, options: ServeOptions
    ) -> Response:
        """将源解析结果转换为 HTTP 响应。

        需要重写（m3u8）时把内容体缓冲成 bytes 再重写；否则流式返回分片。
        """
        if options.rewrite:
            content = b"".join([chunk async for chunk in body])
            content = rewrite_m3u8(content, access_token=options.access_token)
            return self._ok_response(content, options)

        return StreamingResponse(
            body,
            media_type=options.media_type,
            headers=self._headers(options),
        )

    def _headers(self, options: ServeOptions) -> dict:
        """构建响应头"""
        return {
            "Cache-Control": options.cache_header,
            "Access-Control-Allow-Origin": "*",
        }

    def _ok_response(self, content: bytes, options: ServeOptions) -> Response:
        """构建成功响应"""
        return Response(
            content=content,
            media_type=options.media_type,
            headers=self._headers(options),
        )
