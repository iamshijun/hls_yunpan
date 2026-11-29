"""缓存服务 - 负责缓存网盘文件内容，并委托 fsid 存储"""
import aiofiles
import asyncio
import json
from pathlib import Path
from typing import Optional, Dict
import logging
import hashlib
import time

from .fsid_store import FsidStore
from .scope import scoped_key

logger = logging.getLogger(__name__)

class CacheService:
    """本地缓存服务类

    职责：
    - 文件内容缓存（get/set，受 enabled 控制是否落盘）
    - fsid 缓存：委托给注入的 FsidStore（内存/磁盘/Redis）
    """

    def __init__(
        self,
        fsid_store: FsidStore,
        cache_dir: str = "./cache",
        ttl: int = 3600,
        enabled: bool = True,
    ):
        """
        Args:
            fsid_store: fsid 存储后端（由调用方按配置创建，此处只负责委托）。
            cache_dir: 缓存目录
            ttl: 缓存过期时间(秒)
            enabled: 是否启用磁盘缓存。为 False 时（如 Vercel 只读文件系统）
                     跳过所有文件内容磁盘读写。
        """
        self.cache_dir = Path(cache_dir)
        self.ttl = ttl
        self.enabled = enabled
        self.locks = {}  # 文件锁
        self.fsid_store = fsid_store

        # 创建缓存目录（仅在启用磁盘缓存时）
        if self.enabled:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        else:
            logger.info("磁盘缓存已禁用，文件内容不落盘")

    async def close(self) -> None:
        """释放资源（关闭 fsid 存储的底层连接）"""
        await self.fsid_store.close()

    def _get_cache_key(self, path: str, scope: str = "") -> str:
        """生成缓存键（按 token 作用域隔离）"""
        return hashlib.md5(scoped_key(scope, path).encode()).hexdigest()

    def _get_cache_path(self, path: str, scope: str = "") -> Path:
        """获取缓存文件路径"""
        cache_key = self._get_cache_key(path, scope)
        return self.cache_dir / cache_key[:2] / cache_key

    def _get_meta_path(self, path: str, scope: str = "") -> Path:
        """获取元数据文件路径"""
        return self._get_cache_path(path, scope).with_suffix(".meta")

    # ---- fsid 缓存：全部委托给 fsid_store ----

    async def get_fsid(self, file_path: str, scope: str = "") -> Optional[int]:
        """获取文件的fsid，不存在返回None"""
        fsid = await self.fsid_store.get(file_path, scope=scope)
        if fsid is not None:
            logger.info(f"fsid缓存命中: {file_path} -> {fsid}")
        return fsid

    async def set_fsids(self, dir_path: str, fsid_map: Dict[str, int], scope: str = "") -> None:
        """批量设置fsid映射 {file_path: fsid}"""
        await self.fsid_store.set_many(fsid_map, scope=scope)
        logger.info(f"批量fsid缓存已写入 [{dir_path}]: {len(fsid_map)} 条记录")

    async def is_valid(self, path: str, scope: str = "") -> bool:
        """
        检查缓存是否有效

        Args:
            path: 原始路径
            scope: token 作用域（空串 = 默认 token）

        Returns:
            是否有效
        """
        if not self.enabled:
            return False
        meta_path = self._get_meta_path(path, scope)
        if not meta_path.exists():
            return False

        try:
            async with aiofiles.open(meta_path, 'r') as f:
                content = await f.read()
                meta = json.loads(content)

            # 检查是否过期
            return time.time() - meta.get("timestamp", 0) < self.ttl
        except Exception as e:
            logger.error(f"检查缓存有效性失败: {e}")
            return False

    async def get(self, path: str, scope: str = "") -> Optional[bytes]:
        """
        获取缓存内容

        Args:
            path: 原始路径
            scope: token 作用域（空串 = 默认 token）

        Returns:
            缓存内容或None
        """
        if not await self.is_valid(path, scope):
            return None

        cache_path = self._get_cache_path(path, scope)
        if not cache_path.exists():
            return None

        try:
            async with aiofiles.open(cache_path, 'rb') as f:
                content = await f.read()
            logger.info(f"缓存命中: {path}")
            return content
        except Exception as e:
            logger.error(f"读取缓存失败: {e}")
            return None

    async def set(self, path: str, content: bytes, scope: str = "") -> None:
        """
        设置缓存

        Args:
            path: 原始路径
            content: 缓存内容
            scope: token 作用域（空串 = 默认 token）
        """
        if not self.enabled:
            return
        cache_path = self._get_cache_path(path, scope)
        meta_path = self._get_meta_path(path, scope)

        # 创建目录
        cache_path.parent.mkdir(parents=True, exist_ok=True)

        try:
            # 获取锁
            lock_key = self._get_cache_key(path, scope)
            if lock_key not in self.locks:
                self.locks[lock_key] = asyncio.Lock()

            async with self.locks[lock_key]:
                # 写入文件
                async with aiofiles.open(cache_path, 'wb') as f:
                    await f.write(content)

                # 写入元数据
                meta = {
                    "path": path,
                    "timestamp": time.time(),
                    "size": len(content)
                }
                async with aiofiles.open(meta_path, 'w') as f:
                    await f.write(json.dumps(meta))

                logger.info(f"缓存已写入: {path} ({len(content)} bytes)")
        except Exception as e:
            logger.error(f"写入缓存失败: {e}")
            raise
