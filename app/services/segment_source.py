"""HLS 内容源抽象

将"从哪读取 HLS 内容"抽成 SegmentSource 接口，提供两个适配器：
- LocalSource: 本地磁盘（异步流式读取，不再整文件读入内存）
- YunSource:   百度网盘（走 fsid + 缓存 + 下载/流式）

接口返回一个可流式读取的内容体（async iterator of bytes）或 None：
- None 表示本源无法提供该文件（映射 404）
- 返回体始终可迭代，是否缓冲由调用方（HLSProxyService）决定 ——
  需要重写（m3u8）时缓冲成 bytes，否则直接 StreamingResponse。

组合方式决定请求由谁服务：本地模式时仅使用 LocalSource（缺失即 404），
否则使用 YunSource。
"""
import asyncio
import logging
import os
import time
from abc import ABC, abstractmethod
from collections import OrderedDict
from typing import AsyncIterator, Dict, Optional

import aiofiles

from .baiduyun_service import BaiduYunService, YunNotFoundError
from .cache_service import CacheService
from ..utils.paths import HLS_URL_PREFIX, strip_hls_prefix

logger = logging.getLogger(__name__)

# 一个可流式读取的内容体：async iterator，逐块产出字节。
BytesBody = AsyncIterator[bytes]

# 「试过的目录」最多记多少条（防止被大量不同目录撑大）
MAX_TRACKED_DIRS = 128


class SegmentSource(ABC):
    """HLS 内容源。resolve 返回 None 表示本源无法提供该文件。"""

    @abstractmethod
    async def resolve(self, request_path: str) -> Optional[BytesBody]:
        """解析请求路径为可流式读取的内容体。

        Args:
            request_path: HTTP 请求路径（含 /hls 前缀）

        Returns:
            内容体（async iterator of bytes），或 None（本源无法提供该文件）。
        """
        ...


class LocalSource(SegmentSource):
    """本地磁盘内容源（异步流式读取，内存占用恒定）。"""

    def __init__(self, local_path: str):
        self.local_path = local_path

    async def resolve(self, request_path: str) -> Optional[BytesBody]:
        file_path = self._get_local_file_path(request_path)
        if not os.path.exists(file_path):
            return None
        return self._stream_file(file_path)

    def _get_local_file_path(self, request_path: str) -> str:
        """将请求路径映射到本地文件路径。（截掉 hls route 前缀）"""
        rel = strip_hls_prefix(request_path)
        return os.path.join(self.local_path, rel.lstrip('/'))

    def _stream_file(self, file_path: str) -> BytesBody:
        async def gen():
            async with aiofiles.open(file_path, "rb") as f:
                while True:
                    chunk = await f.read(65536)
                    if not chunk:
                        break
                    yield chunk
        return gen()


class YunSource(SegmentSource):
    """百度网盘内容源（按 token 作用域隔离缓存）"""

    def __init__(
        self,
        yun_service: BaiduYunService,
        cache_service: CacheService,
        yun_path_prefix: str = "/apps/asitanokibou/movies",
        cache_segments: bool = False,
        scope: str = "",
        dir_attempt_window: float = 60.0,
    ):
        self.yun_service = yun_service
        self.cache_service = cache_service
        self.yun_path_prefix = yun_path_prefix
        self.cache_segments = cache_segments
        self.scope = scope
        self.dir_attempt_window = dir_attempt_window
        self.dir_locks: Dict[str, asyncio.Lock] = {}
        # 本作用域「试过的目录」：目录 -> 时刻。窗口内不再重复列目录 ——
        # 否则 get_fsid 的 miss（从没缓存 vs 确实没有）分不清，探测 N 个账号时
        # 每次请求都要把未命中的账号重列一遍。
        self._dir_attempts: "OrderedDict[str, float]" = OrderedDict()

    async def resolve(self, request_path: str) -> Optional[BytesBody]:
        yun_path = self._convert_to_yun_path(request_path)
        dir_path = os.path.dirname(yun_path) or "/"

        # 内容缓存
        content = await self.cache_service.get(yun_path, scope=self.scope)
        if content is not None:
            return self._bytes_body(content)

        # fsid（缺失时加载目录后重试）；确定不存在 → None(404)
        fsid = await self._resolve_fsid(yun_path, dir_path)
        if fsid is None:
            return None

        return self._stream_and_cache_chunk(yun_path, fsid)

    def _convert_to_yun_path(self, request_path: str) -> str:
        """将请求路径转换为网盘路径。（截掉 hls route 前缀，后面即为云盘的路径）"""
        rel = strip_hls_prefix(request_path)
        return f"{self.yun_path_prefix}{rel}"

    def _bytes_body(self, content: bytes) -> BytesBody:
        async def gen():
            if content:
                yield content
        return gen()

    def _get_dir_lock(self, dir_path: str) -> asyncio.Lock:
        if dir_path not in self.dir_locks:
            self.dir_locks[dir_path] = asyncio.Lock()
        return self.dir_locks[dir_path]

    async def _load_directory_fsids(self, dir_path: str) -> None:
        """加载目录下所有文件的fsid并缓存。"""
        lock = self._get_dir_lock(dir_path)

        async with lock:
            logger.info(f"开始加载目录 [{dir_path}] 的文件列表和fsid...")
            try:
                files = await self.yun_service.get_file_list_all(dir_path)

                fsid_map = {}
                for file_info in files:
                    file_path = file_info.get("path")
                    fsid = file_info.get("fs_id")
                    if file_path and fsid:
                        fsid_map[file_path] = fsid

                await self.cache_service.set_fsids(dir_path, fsid_map, scope=self.scope)
                logger.info(f"目录 [{dir_path}] 加载完成，共 {len(fsid_map)} 个文件")
            except Exception as e:
                logger.error(f"加载目录 [{dir_path}] 失败: {e}")
                raise

    async def _resolve_fsid(self, yun_path: str, dir_path: str) -> Optional[int]:
        """解析文件的 fsid；未命中时在「本作用域没试过这个目录」的前提下加载一次。

        目录/文件确定不存在（YunNotFoundError）→ 返回 None（调用方映射 404），
        并且同样记账 —— 否则不存在的目录会被每次请求重复列举。
        其他 API 错误（认证/限流等）向上抛：它们可能恢复，不记账。
        """
        fsid = await self.cache_service.get_fsid(yun_path, scope=self.scope)
        if fsid is not None:
            return fsid
        if self._dir_recently_attempted(dir_path):
            return None

        logger.warning(f"文件fsid未缓存，尝试加载目录: {dir_path}")
        try:
            await self._load_directory_fsids(dir_path)
        except YunNotFoundError:
            self._mark_dir_attempted(dir_path)
            return None
        self._mark_dir_attempted(dir_path)
        return await self.cache_service.get_fsid(yun_path, scope=self.scope)

    # ---- 目录「已试过」记账（内存，上限 + 窗口）----

    def _dir_recently_attempted(self, dir_path: str) -> bool:
        attempted_at = self._dir_attempts.get(dir_path)
        if attempted_at is None:
            return False
        if time.monotonic() - attempted_at < self.dir_attempt_window:
            self._dir_attempts.move_to_end(dir_path)
            return True
        del self._dir_attempts[dir_path]
        return False

    def _mark_dir_attempted(self, dir_path: str) -> None:
        self._dir_attempts[dir_path] = time.monotonic()
        self._dir_attempts.move_to_end(dir_path)
        while len(self._dir_attempts) > MAX_TRACKED_DIRS:
            self._dir_attempts.popitem(last=False)

    async def _stream_and_cache_chunk(self, yun_path: str, fsid: int) -> BytesBody:
        """流式下载分片文件并产出字节块。

        需要缓存分片（cache_segments）时才累积整份内容，结束后写入缓存；
        否则直接透传每个字节块，避免把整个分片放进内存。
        """
        if self.cache_segments:
            chunks: list[bytes] = []
            async for chunk in self.yun_service.stream_download(yun_path, fsid=fsid):
                chunks.append(chunk)
                yield chunk
            full = b"".join(chunks)
            await self.cache_service.set(yun_path, full, scope=self.scope)
        else:
            logger.debug(f"分片缓存已禁用，直接流式透传: {yun_path}")
            async for chunk in self.yun_service.stream_download(yun_path, fsid=fsid):
                yield chunk
