"""/metadata/{path} 路由 —— 404 与 502 的区分。"""
import os
import tempfile
import unittest

import httpx
from app.services.baiduyun_service import YunAPIError, YunAuthError, YunNotFoundError
from app.services.metadata_service import MetadataService
from app.services.token_policy import TokenPolicy
from app.services.token_pool import TokenPool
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


class MetadataOverrideTokenTest(unittest.TestCase):
    """`/metadata` 必须与 `/hls` 同一账号视角。"""

    DEFAULT_TOKEN = "default-token"
    OTHER = "other-token"
    META_PATH = f"{PREFIX}/m1/metadata.txt"

    def _client(self, yun=None, policy=None):
        self.yun = yun or FakeYunService(
            files=[{"path": self.META_PATH, "fs_id": 1}],
            contents={self.META_PATH: "title: 云端\ntag: a".encode()},
            access_token=self.DEFAULT_TOKEN,
        )
        service = MetadataService(
            yun_service=self.yun,
            yun_path_prefix=PREFIX,
            local_path="/definitely/not/here",
            token_policy=policy
            or TokenPolicy(
                default_token=self.DEFAULT_TOKEN, allowed=frozenset({self.OTHER})
            ),
        )
        return make_client(metadata_service=service)

    def _tokens_used(self):
        return [token for _method, token in self.yun.token_log]

    def test_no_param_uses_default_token(self):
        response = self._client().get("/metadata/m1")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self._tokens_used())
        self.assertEqual(set(self._tokens_used()), {self.DEFAULT_TOKEN})

    def test_override_token_reaches_search_and_download(self):
        response = self._client().get(f"/metadata/m1?access_token={self.OTHER}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"title": "云端", "tags": ["a"]})
        self.assertEqual(set(self._tokens_used()), {self.OTHER})
        self.assertIn("download", [m for m, _t in self.yun.token_log])

    def test_unknown_token_is_401_without_upstream_calls(self):
        response = self._client().get("/metadata/m1?access_token=sekrit-not-allowed")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.yun.token_log, [])
        self.assertNotIn("sekrit-not-allowed", response.text)

    def test_expired_override_token_is_401(self):
        client = self._client(yun=FakeYunService(search_error=YunAuthError(-6, "身份验证失败")))
        response = client.get(f"/metadata/m1?access_token={self.OTHER}")
        self.assertEqual(response.status_code, 401)
        self.assertIn("请求传入", response.json()["detail"])

    def test_expired_default_token_is_5xx(self):
        client = self._client(yun=FakeYunService(search_error=YunAuthError(-6, "身份验证失败")))
        response = client.get("/metadata/m1")
        self.assertGreaterEqual(response.status_code, 500)
        self.assertIn("默认", response.json()["detail"])

    def test_local_mode_ignores_token(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "m1"))
            with open(os.path.join(root, "m1", "metadata.txt"), "w") as fh:
                fh.write("title: 本地\n")
            service = MetadataService(
                yun_service=FakeYunService(),
                yun_path_prefix=PREFIX,
                local_path=root,
                token_policy=TokenPolicy(default_token=self.DEFAULT_TOKEN),
            )
            response = make_client(metadata_service=service).get(
                "/metadata/m1?access_token=anything-at-all"
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["title"], "本地")


class MetadataPoolProbeTest(unittest.TestCase):
    """多账号池：`/metadata` 与 playlist 用同一套探测与优先级。"""

    TOK_A = "pool-token-a"
    TOK_B = "pool-token-b"
    TOK_C = "pool-token-c"
    META_PATH = f"{PREFIX}/m1/metadata.txt"

    def _client(self, yun=None, tokens=None):
        self.yun = yun or FakeYunService(
            files_by_token={self.TOK_B: [{"path": self.META_PATH, "fs_id": 1}]},
            contents_by_token={self.TOK_B: {self.META_PATH: "title: B 盘\n".encode()}},
        )
        self.pool = TokenPool(tokens or (self.TOK_A, self.TOK_B))
        service = MetadataService(
            yun_service=self.yun,
            yun_path_prefix=PREFIX,
            local_path="/definitely/not/here",
            token_policy=TokenPolicy(
                default_token=self.pool.default_token,
                allowed=frozenset({self.TOK_C}),
                trusted=frozenset(self.pool.tokens),
            ),
            token_pool=self.pool,
        )
        return make_client(metadata_service=service)

    def _probed(self):
        return [token for _m, token in self.yun.token_log]

    def test_metadata_on_second_account_is_found(self):
        response = self._client().get("/metadata/m1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["title"], "B 盘")
        self.assertEqual(self._probed()[:2], [self.TOK_A, self.TOK_B])

    def test_wrong_account_costs_one_search_only(self):
        self._client().get("/metadata/m1")
        searches = [m for m, _t in self.yun.token_log if m == "search"]
        downloads = [m for m, _t in self.yun.token_log if m == "download"]
        self.assertEqual(len(searches), 2)  # A 一次、B 一次
        self.assertEqual(len(downloads), 1)  # 只有 B 下载

    def test_explicit_token_does_not_probe(self):
        response = self._client().get(f"/metadata/m1?access_token={self.TOK_C}")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(set(self._probed()), {self.TOK_C})

    def test_auth_failure_is_skipped_and_cooled(self):
        yun = FakeYunService(
            files_by_token={self.TOK_B: [{"path": self.META_PATH, "fs_id": 1}]},
            contents_by_token={self.TOK_B: {self.META_PATH: "title: B 盘\n".encode()}},
            search_error_by_token={self.TOK_A: YunAuthError(-6, "身份验证失败")},
        )
        client = self._client(yun=yun)
        self.assertEqual(client.get("/metadata/m1").status_code, 200)
        before = self._probed().count(self.TOK_A)
        client.get("/metadata/m1")
        self.assertEqual(self._probed().count(self.TOK_A), before)

    def test_not_found_anywhere_is_404(self):
        response = self._client(yun=FakeYunService()).get("/metadata/m1")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(set(self._probed()), {self.TOK_A, self.TOK_B})

    def test_upstream_error_is_502(self):
        yun = FakeYunService(search_error_by_token={self.TOK_B: YunAPIError(-7, "限流")})
        response = self._client(yun=yun).get("/metadata/m1")
        self.assertEqual(response.status_code, 502)

    def test_single_token_pool_does_not_probe(self):
        yun = FakeYunService(
            files_by_token={self.TOK_A: [{"path": self.META_PATH, "fs_id": 1}]},
            contents_by_token={self.TOK_A: {self.META_PATH: "title: A 盘\n".encode()}},
        )
        response = self._client(yun=yun, tokens=(self.TOK_A,)).get("/metadata/m1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(self._probed()), {self.TOK_A})

    def test_local_mode_does_not_probe(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "m1"))
            with open(os.path.join(root, "m1", "metadata.txt"), "w") as fh:
                fh.write("title: 本地\n")
            service = MetadataService(
                yun_service=FakeYunService(),
                yun_path_prefix=PREFIX,
                local_path=root,
                token_pool=TokenPool((self.TOK_A, self.TOK_B)),
            )
            response = make_client(metadata_service=service).get("/metadata/m1")
            self.assertEqual(response.status_code, 200)

    def test_explicit_default_token_does_not_probe(self):
        client = self._client()
        response = client.get(f"/metadata/m1?access_token={self.TOK_A}")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(set(self._probed()), {self.TOK_A})

    def test_everything_cooling_falls_back_to_the_default_account(self):
        """与 /hls 一致：全在冷却期时退回默认账号试一次，而不是凭空 404。"""
        yun = FakeYunService(
            search_error_by_token={
                self.TOK_A: YunAuthError(-6, "身份验证失败"),
                self.TOK_B: YunAuthError(-6, "身份验证失败"),
            }
        )
        client = self._client(yun=yun)
        self.assertEqual(client.get("/metadata/m1").status_code, 404)
        before = len(self.yun.token_log)
        second = client.get("/metadata/m1")
        self.assertEqual(len(self.yun.token_log) - before, 1)
        self.assertEqual(self._probed()[-1], self.TOK_A)
        self.assertGreaterEqual(second.status_code, 500)

    def test_error_detail_never_carries_a_token(self):
        class LeakyError(RuntimeError):
            def __str__(self):
                return "boom https://pan.baidu.com/rest?access_token=POOL-SECRET-B"

        yun = FakeYunService(search_error_by_token={self.TOK_B: LeakyError()})
        response = self._client(yun=yun).get("/metadata/m1")
        self.assertGreaterEqual(response.status_code, 500)
        self.assertNotIn("POOL-SECRET-B", response.text)


if __name__ == "__main__":
    unittest.main()
