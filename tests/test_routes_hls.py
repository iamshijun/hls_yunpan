"""/hls/{path} 路由 —— 文件类型分派与错误映射。"""
import os
import tempfile
import unittest

from app.services.baiduyun_service import YunAPIError, YunAuthError
from app.services.cache_service import CacheService
from app.services.fsid_store import MemoryFsidStore
from app.services.hls_proxy_service import HLSProxyError, HLSProxyService
from app.services.token_policy import DEFAULT_CHOICE, TokenPolicy, scope_for
from app.services.token_pool import TokenPool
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
            def resolve_token(self, raw):
                return DEFAULT_CHOICE

            async def handle_m3u8_request(self, path, choice=None):
                raise HLSProxyError("Error: boom")

            async def handle_chunk_request(self, path, choice=None):
                raise HLSProxyError("Error: boom")

        client = make_client(hls_proxy_service=Boom())
        response = client.get("/hls/m1/playlist.m3u8")
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json(), {"detail": "Error: boom"})


class OpenModeRouteTest(unittest.TestCase):
    """开放模式下的路由行为：不再 401，但缓存仍按 token 隔离。"""

    DEFAULT_TOKEN = "default-token"
    YUN_SEGMENT = "/apps/x/m1/segment_0001.ts"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.yun = FakeYunService(
            files=[{"path": self.YUN_SEGMENT, "fs_id": 2}],
            contents={self.YUN_SEGMENT: SEGMENT},
            access_token=self.DEFAULT_TOKEN,
        )
        self.service = HLSProxyService(
            yun_service=self.yun,
            cache_service=CacheService(
                fsid_store=MemoryFsidStore(), cache_dir=self._tmp.name, enabled=False
            ),
            yun_path_prefix="/apps/x",
            local_path=os.path.join(self._tmp.name, "no-such-dir"),
            token_policy=TokenPolicy(
                default_token=self.DEFAULT_TOKEN, allow_any=True
            ),
        )
        self.client = make_client(hls_proxy_service=self.service)

    def tearDown(self):
        self._tmp.cleanup()

    def test_unlisted_token_is_accepted_and_forwarded(self):
        response = self.client.get("/hls/m1/segment_0001.ts?access_token=any-token-at-all")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            set(token for _m, token in self.yun.token_log), {"any-token-at-all"}
        )

    def test_caches_are_still_isolated_between_arbitrary_tokens(self):
        self.client.get("/hls/m1/segment_0001.ts?access_token=tok-a")
        lists_after_first = len(self.yun.list_calls)
        self.client.get("/hls/m1/segment_0001.ts?access_token=tok-b")
        self.assertEqual(len(self.yun.list_calls), lists_after_first + 1)

    def test_override_sources_are_bounded(self):
        from app.services.hls_proxy_service import MAX_OVERRIDE_SOURCES

        for i in range(MAX_OVERRIDE_SOURCES + 3):
            self.client.get(f"/hls/m1/segment_0001.ts?access_token=tok-{i}")
        self.assertEqual(len(self.service._override_sources), MAX_OVERRIDE_SOURCES)
        # 最早的已被驱逐，最新的还在
        self.assertNotIn(scope_for("tok-0"), self.service._override_sources)
        self.assertIn(
            scope_for(f"tok-{MAX_OVERRIDE_SOURCES + 2}"), self.service._override_sources
        )

    def test_default_token_requests_do_not_grow_the_override_cache(self):
        self.client.get("/hls/m1/segment_0001.ts")
        self.assertEqual(len(self.service._override_sources), 0)


class TokenPoolProbeTest(unittest.TestCase):
    """多账号池：playlist 按顺序探测，第一个命中的账号决定分片凭证。"""

    TOK_A = "pool-token-a"  # 默认（首位）
    TOK_B = "pool-token-b"
    TOK_C = "pool-token-c"
    PLAYLIST_PATH = "/apps/x/m1/playlist.m3u8"
    SEGMENT_PATH = "/apps/x/m1/segment_0001.ts"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self._tmp.cleanup()

    def _build(self, yun, tokens=None, *, local_path=None):
        self.yun = yun
        self.pool = TokenPool(tokens or (self.TOK_A, self.TOK_B))
        self.service = HLSProxyService(
            yun_service=yun,
            cache_service=CacheService(
                fsid_store=MemoryFsidStore(), cache_dir=self._tmp.name, enabled=False
            ),
            yun_path_prefix="/apps/x",
            local_path=local_path or os.path.join(self._tmp.name, "no-such-dir"),
            token_policy=TokenPolicy(
                default_token=self.pool.default_token,
                allowed=frozenset({self.TOK_C}),
                trusted=frozenset(self.pool.tokens),
            ),
            token_pool=self.pool,
        )
        self.client = make_client(hls_proxy_service=self.service)
        return self.client

    def _yun_with_file_on(self, token, path=PLAYLIST_PATH, payload=None):
        payload = payload if payload is not None else PLAYLIST.encode()
        return FakeYunService(
            files_by_token={token: [{"path": path, "fs_id": 7}]},
            contents_by_token={token: {path: payload}},
        )

    def _tokens_probed(self):
        return [token for _m, token in self.yun.token_log]

    # ---- 命中与注入 ----

    def test_hit_on_second_account_injects_its_token(self):
        client = self._build(self._yun_with_file_on(self.TOK_B))
        response = client.get("/hls/m1/playlist.m3u8")
        self.assertEqual(response.status_code, 200)
        self.assertIn(f"access_token={self.TOK_B}", response.text)
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        # 先探测 A，再命中 B
        self.assertEqual(self._tokens_probed()[:2], [self.TOK_A, self.TOK_B])

    def test_segments_of_the_winning_account_are_served(self):
        yun = FakeYunService(
            files_by_token={self.TOK_B: [
                {"path": self.PLAYLIST_PATH, "fs_id": 7},
                {"path": self.SEGMENT_PATH, "fs_id": 8},
            ]},
            contents_by_token={self.TOK_B: {
                self.PLAYLIST_PATH: PLAYLIST.encode(),
                self.SEGMENT_PATH: SEGMENT,
            }},
        )
        client = self._build(yun)
        playlist = client.get("/hls/m1/playlist.m3u8")
        uris = [
            line.strip() for line in playlist.text.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        self.assertTrue(uris)
        for uri in uris:
            chunk = client.get(f"/hls/m1/{uri}")
            self.assertEqual(chunk.status_code, 200, uri)
            self.assertEqual(chunk.content, SEGMENT)

    def test_hit_on_default_account_does_not_inject(self):
        client = self._build(self._yun_with_file_on(self.TOK_A))
        response = client.get("/hls/m1/playlist.m3u8")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("access_token", response.text)
        self.assertEqual(response.headers["cache-control"], "public, max-age=3600")

    # ---- 探测成本 ----

    def test_repeated_request_does_not_relist_directories(self):
        client = self._build(self._yun_with_file_on(self.TOK_B))
        client.get("/hls/m1/playlist.m3u8")
        lists_after_first = len(self.yun.list_calls)
        self.assertGreater(lists_after_first, 0)
        client.get("/hls/m1/playlist.m3u8")
        self.assertEqual(len(self.yun.list_calls), lists_after_first)

    # ---- 显式 token ----

    def test_explicit_token_does_not_probe_the_pool(self):
        client = self._build(self._yun_with_file_on(self.TOK_B))
        response = client.get(f"/hls/m1/playlist.m3u8?access_token={self.TOK_C}")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(set(self._tokens_probed()), {self.TOK_C})

    def test_explicit_default_token_does_not_probe_either(self):
        """点名默认账号也算「指定了 token」—— 不能从别的盘拿文件给他。"""
        client = self._build(self._yun_with_file_on(self.TOK_B))
        response = client.get(f"/hls/m1/playlist.m3u8?access_token={self.TOK_A}")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(set(self._tokens_probed()), {self.TOK_A})

    def test_error_body_never_carries_a_pool_token(self):
        class LeakyError(RuntimeError):
            def __str__(self):
                return "boom https://pan.baidu.com/rest?access_token=POOL-SECRET-B"

        yun = FakeYunService(list_error_by_token={self.TOK_B: LeakyError()})
        client = self._build(yun)
        response = client.get("/hls/m1/playlist.m3u8")
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("POOL-SECRET-B", response.text)

    # ---- 失败分类 ----

    def test_auth_failure_is_skipped_and_cooled(self):
        yun = FakeYunService(
            files_by_token={self.TOK_B: [{"path": self.PLAYLIST_PATH, "fs_id": 7}]},
            contents_by_token={self.TOK_B: {self.PLAYLIST_PATH: PLAYLIST.encode()}},
            list_error_by_token={self.TOK_A: YunAuthError(-6, "身份验证失败")},
        )
        client = self._build(yun)
        self.assertEqual(client.get("/hls/m1/playlist.m3u8").status_code, 200)
        self.assertIn(self.TOK_B, self._tokens_probed())
        # 冷却后不再碰 A
        before = self._tokens_probed().count(self.TOK_A)
        client.get("/hls/m1/playlist.m3u8")
        self.assertEqual(self._tokens_probed().count(self.TOK_A), before)

    def test_not_found_everywhere_is_404(self):
        client = self._build(FakeYunService())
        response = client.get("/hls/m1/playlist.m3u8")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(set(self._tokens_probed()), {self.TOK_A, self.TOK_B})

    def test_upstream_error_on_any_account_is_502(self):
        yun = FakeYunService(
            list_error_by_token={self.TOK_B: YunAPIError(-7, "限流")}
        )
        client = self._build(yun)
        response = client.get("/hls/m1/playlist.m3u8")
        self.assertEqual(response.status_code, 502)

    def test_everything_cooling_falls_back_to_the_default_account(self):
        """全部在冷却期时不凭空报 404：退回默认账号单账号路径（至多 1 次探测）。"""
        yun = FakeYunService(
            list_error_by_token={
                self.TOK_A: YunAuthError(-6, "身份验证失败"),
                self.TOK_B: YunAuthError(-6, "身份验证失败"),
            }
        )
        client = self._build(yun)
        self.assertEqual(client.get("/hls/m1/playlist.m3u8").status_code, 404)
        probed_before = len(self.yun.token_log)
        second = client.get("/hls/m1/playlist.m3u8")
        # 冷却期：只碰默认账号一次，不是 0 次也不是 N 次
        self.assertEqual(len(self.yun.token_log) - probed_before, 1)
        self.assertEqual(self._tokens_probed()[-1], self.TOK_A)
        self.assertGreaterEqual(second.status_code, 500)

    # ---- 不探测的场景 ----

    def test_single_token_pool_does_not_probe(self):
        client = self._build(self._yun_with_file_on(self.TOK_A), tokens=(self.TOK_A,))
        response = client.get("/hls/m1/playlist.m3u8")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(self._tokens_probed()), {self.TOK_A})

    def test_local_mode_does_not_probe(self):
        root = os.path.join(self._tmp.name, "local")
        os.makedirs(os.path.join(root, "m1"))
        with open(os.path.join(root, "m1", "playlist.m3u8"), "w") as fh:
            fh.write(PLAYLIST)
        client = self._build(FakeYunService(), local_path=root)
        response = client.get("/hls/m1/playlist.m3u8")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.yun.token_log, [])


class OverrideTokenRouteTest(unittest.TestCase):
    """播放链接上的 ?access_token= —— 准入、转发、缓存隔离、本地模式。"""

    DEFAULT_TOKEN = "default-token"
    OTHER = "other-token"
    THIRD = "third-token"
    YUN_PLAYLIST = "/apps/x/m1/playlist.m3u8"
    YUN_SEGMENT = "/apps/x/m1/segment_0001.ts"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.service = self._cloud_service()
        self.client = make_client(hls_proxy_service=self.service)

    def tearDown(self):
        self._tmp.cleanup()

    def _yun(self):
        return FakeYunService(
            files=[
                {"path": self.YUN_PLAYLIST, "fs_id": 1},
                {"path": self.YUN_SEGMENT, "fs_id": 2},
            ],
            contents={
                self.YUN_PLAYLIST: PLAYLIST.encode(),
                self.YUN_SEGMENT: SEGMENT,
            },
            access_token=self.DEFAULT_TOKEN,
        )

    def _policy(self):
        return TokenPolicy(
            default_token=self.DEFAULT_TOKEN,
            allowed=frozenset({self.OTHER, self.THIRD}),
        )

    def _cloud_service(self, yun=None, policy=None):
        self.yun = yun or self._yun()
        return HLSProxyService(
            yun_service=self.yun,
            cache_service=CacheService(
                fsid_store=MemoryFsidStore(), cache_dir=self._tmp.name, enabled=False
            ),
            yun_path_prefix="/apps/x",
            local_path=os.path.join(self._tmp.name, "no-such-dir"),
            token_policy=policy or self._policy(),
        )

    def _tokens_used(self):
        return [token for _method, token in self.yun.token_log]

    # ---- 转发 ----

    def test_default_token_used_without_param(self):
        response = self.client.get("/hls/m1/playlist.m3u8")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self._tokens_used())
        self.assertEqual(set(self._tokens_used()), {self.DEFAULT_TOKEN})

    def test_override_token_reaches_upstream(self):
        response = self.client.get(f"/hls/m1/playlist.m3u8?access_token={self.OTHER}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(self._tokens_used()), {self.OTHER})

    def test_override_token_used_for_chunks(self):
        response = self.client.get(f"/hls/m1/segment_0001.ts?access_token={self.OTHER}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, SEGMENT)
        self.assertEqual(set(self._tokens_used()), {self.OTHER})

    # ---- 准入 ----

    def test_unknown_token_is_401_without_upstream_calls(self):
        response = self.client.get("/hls/m1/playlist.m3u8?access_token=sekrit-not-allowed")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.yun.token_log, [])
        self.assertNotIn("sekrit-not-allowed", response.text)

    def test_unknown_token_rejected_for_chunks_too(self):
        response = self.client.get("/hls/m1/segment_0001.ts?access_token=sekrit-not-allowed")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.yun.token_log, [])

    def test_empty_allowlist_rejects_every_override(self):
        service = self._cloud_service(policy=TokenPolicy(default_token=self.DEFAULT_TOKEN))
        client = make_client(hls_proxy_service=service)
        self.assertEqual(
            client.get(f"/hls/m1/playlist.m3u8?access_token={self.OTHER}").status_code, 401
        )

    def test_empty_param_behaves_like_absent(self):
        response = self.client.get("/hls/m1/playlist.m3u8?access_token=")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(self._tokens_used()), {self.DEFAULT_TOKEN})

    def test_param_equal_to_default_behaves_like_absent(self):
        response = self.client.get(f"/hls/m1/playlist.m3u8?access_token={self.DEFAULT_TOKEN}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(self._tokens_used()), {self.DEFAULT_TOKEN})

    # ---- 缓存隔离 ----

    def test_caches_are_isolated_per_token(self):
        self.client.get(f"/hls/m1/segment_0001.ts?access_token={self.OTHER}")
        lists_after_first = len(self.yun.list_calls)
        self.client.get(f"/hls/m1/segment_0001.ts?access_token={self.THIRD}")
        self.assertEqual(len(self.yun.list_calls), lists_after_first + 1)
        # 同一 token 再来一次 → 命中自己作用域的 fsid，不再列目录
        self.client.get(f"/hls/m1/segment_0001.ts?access_token={self.OTHER}")
        self.assertEqual(len(self.yun.list_calls), lists_after_first + 1)

    def test_default_scope_cache_not_reused_by_override(self):
        self.client.get("/hls/m1/segment_0001.ts")
        lists_after_default = len(self.yun.list_calls)
        self.client.get(f"/hls/m1/segment_0001.ts?access_token={self.OTHER}")
        self.assertEqual(len(self.yun.list_calls), lists_after_default + 1)

    # ---- m3u8 注入（让播放器能把分片取完）----

    def test_playlist_body_carries_token_on_every_uri(self):
        response = self.client.get(f"/hls/m1/playlist.m3u8?access_token={self.OTHER}")
        uris = [
            line.strip()
            for line in response.text.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        self.assertTrue(uris)
        for uri in uris:
            self.assertIn(f"access_token={self.OTHER}", uri)

    def test_playlist_body_has_no_token_without_param(self):
        response = self.client.get("/hls/m1/playlist.m3u8")
        self.assertNotIn("access_token", response.text)

    def test_playlist_is_not_shared_cacheable_when_override(self):
        response = self.client.get(f"/hls/m1/playlist.m3u8?access_token={self.OTHER}")
        self.assertEqual(response.headers["cache-control"], "private, no-store")

    def test_playlist_cache_header_unchanged_without_param(self):
        response = self.client.get("/hls/m1/playlist.m3u8")
        self.assertEqual(response.headers["cache-control"], "public, max-age=3600")

    def test_chunk_cache_header_unchanged_when_override(self):
        response = self.client.get(f"/hls/m1/segment_0001.ts?access_token={self.OTHER}")
        self.assertEqual(response.headers["cache-control"], "no-cache")

    def test_player_can_fetch_every_segment_from_the_playlist(self):
        """端到端：按播放器的做法把 playlist 里的 URI 逐个取回。"""
        playlist = self.client.get(f"/hls/m1/playlist.m3u8?access_token={self.OTHER}")
        uris = [
            line.strip()
            for line in playlist.text.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        for uri in uris:
            chunk = self.client.get(f"/hls/m1/{uri}")
            self.assertEqual(chunk.status_code, 200, uri)
            self.assertEqual(chunk.content, SEGMENT)

    # ---- 鉴权失败语义 ----

    def test_expired_override_token_is_401(self):
        self.yun.list_error = YunAuthError(-6, "身份验证失败")
        response = self.client.get(f"/hls/m1/playlist.m3u8?access_token={self.OTHER}")
        self.assertEqual(response.status_code, 401)
        self.assertIn("请求传入", response.json()["detail"])
        self.assertNotIn(self.OTHER, response.text)

    def test_expired_override_token_is_401_for_chunks_too(self):
        """分片请求在响应开始之前（需先列目录拿 fsid）仍能给出 401。"""
        self.yun.list_error = YunAuthError(-6, "身份验证失败")
        response = self.client.get(f"/hls/m1/segment_0001.ts?access_token={self.OTHER}")
        self.assertEqual(response.status_code, 401)
        self.assertIn("请求传入", response.json()["detail"])

    def test_expired_default_token_is_5xx(self):
        self.yun.list_error = YunAuthError(-6, "身份验证失败")
        response = self.client.get("/hls/m1/playlist.m3u8")
        self.assertGreaterEqual(response.status_code, 500)
        self.assertIn("默认", response.json()["detail"])
        self.assertNotIn(self.DEFAULT_TOKEN, response.text)

    def test_missing_default_token_is_reported_as_not_configured(self):
        service = self._cloud_service(policy=TokenPolicy(default_token=None))
        self.yun.list_error = YunAuthError(-6, "身份验证失败")
        client = make_client(hls_proxy_service=service)
        response = client.get("/hls/m1/playlist.m3u8")
        self.assertGreaterEqual(response.status_code, 500)
        self.assertIn("未配置", response.json()["detail"])

    # ---- 本地模式 ----

    def test_local_mode_ignores_token(self):
        root = os.path.join(self._tmp.name, "local")
        os.makedirs(os.path.join(root, "m1"))
        with open(os.path.join(root, "m1", "playlist.m3u8"), "w") as fh:
            fh.write(PLAYLIST)
        service = HLSProxyService(
            yun_service=FakeYunService(),
            cache_service=CacheService(
                fsid_store=MemoryFsidStore(), cache_dir=self._tmp.name, enabled=False
            ),
            yun_path_prefix="/apps/x",
            local_path=root,
            token_policy=TokenPolicy(default_token=self.DEFAULT_TOKEN),
        )
        client = make_client(hls_proxy_service=service)
        response = client.get("/hls/m1/playlist.m3u8?access_token=anything-at-all")
        self.assertEqual(response.status_code, 200)
        self.assertIn("segment_0001.ts", response.text)


if __name__ == "__main__":
    unittest.main()
