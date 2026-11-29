"""app/services/hls_proxy_service.py —— 请求流水线、响应构建、错误映射。"""
import os
import tempfile
import unittest

from fastapi.responses import StreamingResponse

from app.services.baiduyun_service import YunNotFoundError
from app.services.cache_service import CacheService
from app.services.fsid_store import MemoryFsidStore
from app.services.hls_proxy_service import HLSProxyError, HLSProxyService
from app.services.segment_source import SegmentSource, YunSource
from tests.helpers import FakeYunService

PLAYLIST = (
    "#EXTM3U\n"
    "#EXT-X-KEY:METHOD=AES-128,URI=\"https://example.com/key\"\n"
    "#EXTINF:10.0,\n"
    "segment_0001.ts\n"
    "#EXT-X-ENDLIST\n"
)
SEGMENT = b"\x47" * 512


class FailingSource(SegmentSource):
    async def resolve(self, request_path):
        raise RuntimeError("upstream exploded")


class LocalModeTest(unittest.IsolatedAsyncioTestCase):
    """本地模式：LOCAL_PATH 存在时仅从磁盘服务，缺失即 404。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        os.makedirs(os.path.join(self.root, "m1"))
        with open(os.path.join(self.root, "m1", "playlist.m3u8"), "w") as fh:
            fh.write(PLAYLIST)
        with open(os.path.join(self.root, "m1", "segment_0001.ts"), "wb") as fh:
            fh.write(SEGMENT)
        self.service = self._build()

    def tearDown(self):
        self._tmp.cleanup()

    def _build(self, cache_segments=False):
        return HLSProxyService(
            yun_service=FakeYunService(),
            cache_service=CacheService(
                fsid_store=MemoryFsidStore(), cache_dir=self._tmp.name, enabled=False
            ),
            yun_path_prefix="/apps/x",
            cache_segments=cache_segments,
            local_path=self.root,
        )

    def test_local_source_selected(self):
        self.assertIsInstance(self.service.source, SegmentSource)
        self.assertEqual(self.service.source.__class__.__name__, "LocalSource")

    async def test_m3u8_is_buffered_and_rewritten(self):
        response = await self.service.handle_m3u8_request("/hls/m1/playlist.m3u8")
        body = response.body.decode()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.media_type, "application/vnd.apple.mpegurl")
        self.assertNotIn("#EXT-X-KEY", body)
        self.assertIn("segment_0001.ts", body)
        # m3u8 需要重写 → 走缓冲分支（非 StreamingResponse）
        self.assertNotIsInstance(response, StreamingResponse)

    async def test_m3u8_cache_header(self):
        response = await self.service.handle_m3u8_request("/hls/m1/playlist.m3u8")
        self.assertEqual(response.headers["cache-control"], "public, max-age=3600")
        self.assertEqual(response.headers["access-control-allow-origin"], "*")

    async def test_chunk_is_streamed(self):
        response = await self.service.handle_chunk_request("/hls/m1/segment_0001.ts")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.media_type, "video/mp2t")
        collected = b"".join([chunk async for chunk in response.body_iterator])
        self.assertEqual(collected, SEGMENT)

    async def test_chunk_cache_header_without_segment_cache(self):
        response = await self.service.handle_chunk_request("/hls/m1/segment_0001.ts")
        self.assertEqual(response.headers["cache-control"], "no-cache")

    async def test_chunk_cache_header_with_segment_cache(self):
        service = self._build(cache_segments=True)
        response = await service.handle_chunk_request("/hls/m1/segment_0001.ts")
        self.assertEqual(response.headers["cache-control"], "public, max-age=86400")

    async def test_missing_file_returns_404(self):
        response = await self.service.handle_chunk_request("/hls/m1/missing.ts")
        self.assertEqual(response.status_code, 404)
        self.assertIn("File not found", response.body.decode())

    async def test_source_error_wrapped_as_hls_proxy_error(self):
        self.service.source = FailingSource()
        with self.assertRaises(HLSProxyError):
            await self.service.handle_m3u8_request("/hls/m1/playlist.m3u8")
        with self.assertRaises(HLSProxyError):
            await self.service.handle_chunk_request("/hls/m1/segment_0001.ts")


class CloudModeTest(unittest.IsolatedAsyncioTestCase):
    """LOCAL_PATH 不存在 → 使用 YunSource。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.yun = FakeYunService(
            files=[{"path": "/apps/x/m1/segment_0001.ts", "fs_id": 222}],
            contents={"/apps/x/m1/segment_0001.ts": b"cloud-bytes"},
        )
        self.service = HLSProxyService(
            yun_service=self.yun,
            cache_service=CacheService(
                fsid_store=MemoryFsidStore(), cache_dir=self._tmp.name, enabled=False
            ),
            yun_path_prefix="/apps/x",
            local_path=os.path.join(self._tmp.name, "does-not-exist"),
        )

    def tearDown(self):
        self._tmp.cleanup()

    def test_yun_source_selected(self):
        self.assertIsInstance(self.service.source, YunSource)

    async def test_serves_cloud_chunk(self):
        response = await self.service.handle_chunk_request("/hls/m1/segment_0001.ts")
        collected = b"".join([chunk async for chunk in response.body_iterator])
        self.assertEqual(collected, b"cloud-bytes")

    async def test_cloud_missing_returns_404(self):
        self.yun.list_error = YunNotFoundError(-9, "文件不存在")
        response = await self.service.handle_chunk_request("/hls/m1/none.ts")
        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
