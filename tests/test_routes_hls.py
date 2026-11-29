"""/hls/{path} 路由 —— 文件类型分派与错误映射。"""
import os
import tempfile
import unittest

from app.services.cache_service import CacheService
from app.services.fsid_store import MemoryFsidStore
from app.services.hls_proxy_service import HLSProxyError, HLSProxyService
from tests.helpers import FakeYunService, make_client

PLAYLIST = (
    "#EXTM3U\n"
    "#EXT-X-KEY:METHOD=AES-128,URI=\"k\"\n"
    "#EXTINF:10.0,\n"
    "segment_0001.ts\n"
)
SEGMENT = b"\x47" * 1024


class HlsRouteTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = os.path.join(self._tmp.name, "hls")
        os.makedirs(os.path.join(root, "m1"))
        with open(os.path.join(root, "m1", "playlist.m3u8"), "w") as fh:
            fh.write(PLAYLIST)
        with open(os.path.join(root, "m1", "segment_0001.ts"), "wb") as fh:
            fh.write(SEGMENT)
        # 无扩展名文件，用于验证 Accept 头分派
        with open(os.path.join(root, "m1", "noext"), "w") as fh:
            fh.write(PLAYLIST)

        self.service = HLSProxyService(
            yun_service=FakeYunService(),
            cache_service=CacheService(
                fsid_store=MemoryFsidStore(), cache_dir=self._tmp.name, enabled=False
            ),
            yun_path_prefix="/apps/x",
            local_path=root,
        )
        self.client = make_client(hls_proxy_service=self.service)

    def tearDown(self):
        self._tmp.cleanup()

    def test_m3u8_playlist_served_and_rewritten(self):
        response = self.client.get("/hls/m1/playlist.m3u8")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "application/vnd.apple.mpegurl")
        self.assertNotIn("#EXT-X-KEY", response.text)
        self.assertIn("segment_0001.ts", response.text)

    def test_ts_chunk_served(self):
        response = self.client.get("/hls/m1/segment_0001.ts")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "video/mp2t")
        self.assertEqual(response.content, SEGMENT)

    def test_unknown_extension_defaults_to_chunk(self):
        response = self.client.get("/hls/m1/noext")
        self.assertEqual(response.headers["content-type"], "video/mp2t")

    def test_accept_header_routes_to_m3u8(self):
        response = self.client.get(
            "/hls/m1/noext", headers={"accept": "application/vnd.apple.mpegurl"}
        )
        self.assertEqual(response.headers["content-type"], "application/vnd.apple.mpegurl")
        self.assertNotIn("#EXT-X-KEY", response.text)

    def test_missing_file_404(self):
        response = self.client.get("/hls/m1/nope.ts")
        self.assertEqual(response.status_code, 404)
        self.assertIn("File not found", response.text)

    def test_proxy_error_maps_to_json_500(self):
        class Boom:
            async def handle_m3u8_request(self, path):
                raise HLSProxyError("Error: boom")

            async def handle_chunk_request(self, path):
                raise HLSProxyError("Error: boom")

        client = make_client(hls_proxy_service=Boom())
        response = client.get("/hls/m1/playlist.m3u8")
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json(), {"detail": "Error: boom"})


if __name__ == "__main__":
    unittest.main()
