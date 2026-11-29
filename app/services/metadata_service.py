"""Metadata 服务

编排元数据文件的读取：
- 本地模式：直接读取本地 metadata.txt
- 云模式：通过 search API 定位文件 → fsid → download → parse

凭证与 `/hls` 用同一套规则（默认 token / 白名单覆盖 token），保证元数据与分片
来自同一个账号。
"""
import logging
import os
from typing import Any, Dict, Optional

from .baiduyun_service import BaiduYunService, YunAuthError, YunNotFoundError
from .token_policy import DEFAULT_CHOICE, TokenChoice, TokenPolicy, resolve_for_request
from ..utils.metadata_parser import parse_metadata
from ..utils.paths import is_local_mode

logger = logging.getLogger(__name__)

METADATA_FILENAME = "metadata.txt"


class MetadataService:
    """根据 clean_path 读取对应的 metadata.txt。"""

    def __init__(
        self,
        yun_service: BaiduYunService,
        yun_path_prefix: str,
        local_path: str,
        token_policy: Optional[TokenPolicy] = None,
    ):
        self.yun = yun_service
        self.yun_prefix = yun_path_prefix.rstrip("/")
        self.local_mode = is_local_mode(local_path)
        self.local_path = local_path
        self.token_policy = token_policy or TokenPolicy()

    def resolve_token(self, requested: Optional[str]) -> TokenChoice:
        """解析 access_token；本地模式下忽略且不校验（内容来自磁盘）。"""
        return resolve_for_request(self.token_policy, self.local_mode, requested)

    async def get_metadata(
        self, clean_path: str, choice: Optional[TokenChoice] = None
    ) -> Optional[Dict[str, Any]]:
        """根据路径获取元数据。

        Args:
            clean_path: 不含开头 `/` 的相对路径（如 `hdsn-006` 或 `movies/abc`）
            choice: 本次请求的凭证选择（None = 默认 token）

        Returns:
            解析后的字段 dict；文件不存在 / 读取失败时返回 None。
        """
        choice = choice or DEFAULT_CHOICE
        clean_path = clean_path.strip().lstrip("/").rstrip("/")
        if not clean_path:
            return None

        rel = f"{clean_path}/{METADATA_FILENAME}"

        if self.local_mode:
            return self._read_local(rel)

        yun = self._yun_for(choice)

        # 云模式：搜索 + 精确匹配文件名（避免搜到别的目录下的同名文件）
        yun_dir = f"{self.yun_prefix}/{clean_path}"
        try:
            files = await yun.search_file(key=METADATA_FILENAME, dir_path=yun_dir)
        except YunNotFoundError as e:
            logger.info(f"metadata 目录不存在 [{yun_dir}]: {e}")
            return None
        except YunAuthError as e:
            raise self.token_policy.auth_error(choice) from e
        # 其他错误（限流/网络等）向上抛，由路由映射 502/500，而不是误报 404

        match = next(
            (f for f in files if os.path.basename(f.get("path", "")) == METADATA_FILENAME),
            None,
        )
        if not match:
            return None

        fsid = match.get("fs_id")
        path = match.get("path")
        try:
            content = await yun.download_file(path, fsid=fsid)
        except YunNotFoundError as e:
            logger.info(f"metadata 文件不存在 [{path}]: {e}")
            return None
        except YunAuthError as e:
            raise self.token_policy.auth_error(choice) from e

        try:
            return parse_metadata(content.decode("utf-8", errors="replace"))
        except Exception as e:
            logger.error(f"解析 metadata 失败 [{path}]: {e}")
            return None

    def _yun_for(self, choice: TokenChoice) -> BaiduYunService:
        """覆盖 token → 共享客户端、只换凭证的视图。"""
        if not choice.is_override:
            return self.yun
        return self.yun.for_token(choice.token)

    def _read_local(self, rel: str) -> Optional[Dict[str, Any]]:
        path = os.path.join(self.local_path, rel)
        if not os.path.isfile(path):
            return None
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                return parse_metadata(f.read())
        except Exception as e:
            logger.error(f"读取本地 metadata 失败 [{path}]: {e}")
            return None
