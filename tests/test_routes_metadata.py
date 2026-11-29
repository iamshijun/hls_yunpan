"""/metadata/{path} 路由 —— 404 与 502 的区分。"""
import os
import tempfile
import unittest

import httpx
from app.services.baiduyun_service import YunAPIError, YunNotFoundError
from app.services.metadata_service import MetadataService
from tests.helpers import FakeYunService, make_client

PREFIX = "/apps/asitanokibou/movies"


class MetadataRouteLocalModeTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        os.makedirs(os.path.join(self.root, "m1"))
        with open(os.path.join(self.root, "m1", "metadata.txt"), "w") as fh:
            fh.write("title: 某影片\ntag: 剧情, 悬疑\n")
        self.service = MetadataService(
            yun_service=FakeYunService(), yun_path_prefix=PREFIX, local_path=self.root
        )
        self.client = make_client(metadata_service=self.service)

    def tearDown(self):
        self._tmp.cleanup()

    def test_returns_parsed_metadata(self):
        response = self.client.get("/metadata/m1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"title": "某影片", "tags": ["剧情", "悬疑"]})

    def test_trailing_slash_tolerated(self):
        self.assertEqual(self.client.get("/metadata/m1/").status_code, 200)

    def test_missing_metadata_404(self):
        response = self.client.get("/metadata/unknown")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"], "metadata not found")

    def test_root_path_404(self):
        self.assertEqual(self.client.get("/metadata/").status_code, 404)


class MetadataRouteCloudModeTest(unittest.TestCase):
    """云模式下上游失败必须报 502，不能报 404（否则前端误以为没有 metadata）。"""

    def _client(self, service):
        return make_client(metadata_service=service)

    def test_returns_metadata_from_cloud(self):
        yun = FakeYunService(
            files=[{"path": f"{PREFIX}/m1/metadata.txt", "fs_id": 1}],
            contents={f"{PREFIX}/m1/metadata.txt": "title: 云端\ntag: a,b".encode()},
        )
        service = MetadataService(
            yun_service=yun, yun_path_prefix=PREFIX, local_path="/definitely/not/here"
        )
        response = self._client(service).get("/metadata/m1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"title": "云端", "tags": ["a", "b"]})

    def test_remote_dir_missing_is_404(self):
        yun = FakeYunService(search_error=YunNotFoundError(-9, "目录不存在"))
        service = MetadataService(
            yun_service=yun, yun_path_prefix=PREFIX, local_path="/definitely/not/here"
        )
        self.assertEqual(self._client(service).get("/metadata/m1").status_code, 404)

    def test_upstream_api_error_is_502(self):
        yun = FakeYunService(search_error=YunAPIError(-6, "认证失败"))
        service = MetadataService(
            yun_service=yun, yun_path_prefix=PREFIX, local_path="/definitely/not/here"
        )
        response = self._client(service).get("/metadata/m1")
        self.assertEqual(response.status_code, 502)
        self.assertIn("网盘服务不可用", response.json()["detail"])

    def test_httpx_error_is_502(self):
        yun = FakeYunService(search_error=httpx.ConnectError("dns fail"))
        service = MetadataService(
            yun_service=yun, yun_path_prefix=PREFIX, local_path="/definitely/not/here"
        )
        self.assertEqual(self._client(service).get("/metadata/m1").status_code, 502)


if __name__ == "__main__":
    unittest.main()
