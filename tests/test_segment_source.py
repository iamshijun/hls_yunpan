"""app/services/segment_source.py —— LocalSource 流式读取 / YunSource 解析链。"""
import os
import tempfile
import unittest

from app.services.baiduyun_service import YunAPIError, YunNotFoundError
from app.services.cache_service import CacheService
from app.services.fsid_store import MemoryFsidStore
from app.services.segment_source import LocalSource, YunSource
from tests.helpers import FakeYunService

PREFIX = "/apps/asitanokibou/movies"
YUN_DIR = f"{PREFIX}/m1"
YUN_PATH = f"{YUN_DIR}/segment_0001.ts"


async def drain(body):
    return b"".join([chunk async for chunk in body])


class LocalSourceTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, rel, content: bytes):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(content)
        return path

    async def test_streams_existing_file(self):
        self._write("m1/segment_0001.ts", b"0123456789")
        body = await LocalSource(self.root).resolve("/hls/m1/segment_0001.ts")
        self.assertEqual(await drain(body), b"0123456789")

    async def test_missing_file_returns_none(self):
        self.assertIsNone(await LocalSource(self.root).resolve("/hls/m1/nope.ts"))

    async def test_nested_path_mapping(self):
        self._write("a/b/c.m3u8", b"#EXTM3U")
        source = LocalSource(self.root)
        self.assertEqual(
            source._get_local_file_path("/hls/a/b/c.m3u8"), os.path.join(self.root, "a/b/c.m3u8")
        )

    async def test_path_without_hls_prefix_maps_from_root(self):
        self._write("m1/x.ts", b"x")
        source = LocalSource(self.root)
        self.assertEqual(source._get_local_file_path("/m1/x.ts"), os.path.join(self.root, "m1/x.ts"))

    async def test_large_file_streamed_in_chunks(self):
        payload = b"a" * 200_000
        self._write("m1/big.ts", payload)
        body = await LocalSource(self.root).resolve("/hls/m1/big.ts")
        chunks = [chunk async for chunk in body]
        self.assertGreater(len(chunks), 1)
        self.assertEqual(b"".join(chunks), payload)


class YunSourceTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.fsid_store = MemoryFsidStore()
        self.yun = FakeYunService(
            files=[{"path": YUN_PATH, "fs_id": 222}],
            contents={YUN_PATH: b"abcdefgh"},
        )

    def tearDown(self):
        self._tmp.cleanup()

    def _cache(self, enabled=False):
        return CacheService(
            fsid_store=self.fsid_store,
            cache_dir=self._tmp.name,
            ttl=3600,
            enabled=enabled,
        )

    def _source(self, cache, cache_segments=False, scope=""):
        return YunSource(
            yun_service=self.yun,
            cache_service=cache,
            yun_path_prefix=PREFIX,
            cache_segments=cache_segments,
            scope=scope,
        )

    # ---- token 作用域 ----

    async def test_cached_fsid_of_other_scope_is_a_miss(self):
        cache = self._cache()
        await cache.set_fsids(YUN_DIR, {YUN_PATH: 111}, scope="s1")
        body = await self._source(cache, scope="s2").resolve("/hls/m1/segment_0001.ts")
        self.assertEqual(await drain(body), b"abcdefgh")
        # 不能用 s1 的 fsid，必须自己列目录
        self.assertEqual(self.yun.list_calls, [YUN_DIR])
        self.assertEqual(self.yun.stream_calls, [(YUN_PATH, 222)])

    async def test_cached_fsid_of_same_scope_is_a_hit(self):
        cache = self._cache()
        await cache.set_fsids(YUN_DIR, {YUN_PATH: 111}, scope="s1")
        body = await self._source(cache, scope="s1").resolve("/hls/m1/segment_0001.ts")
        self.assertEqual(await drain(body), b"abcdefgh")
        self.assertEqual(self.yun.list_calls, [])
        self.assertEqual(self.yun.stream_calls, [(YUN_PATH, 111)])

    async def test_segment_cache_honours_scope(self):
        cache = self._cache(enabled=True)
        await cache.set_fsids(YUN_DIR, {YUN_PATH: 111}, scope="s1")
        self.yun.contents[YUN_PATH] = b"0123456789"
        body = await self._source(cache, True, scope="s1").resolve("/hls/m1/segment_0001.ts")
        await drain(body)
        self.assertEqual(await cache.get(YUN_PATH, scope="s1"), b"0123456789")
        self.assertIsNone(await cache.get(YUN_PATH))

    async def test_path_conversion(self):
        source = self._source(self._cache())
        self.assertEqual(source._convert_to_yun_path("/hls/m1/segment_0001.ts"), YUN_PATH)

    async def test_streams_when_fsid_cached(self):
        cache = self._cache()
        await cache.set_fsids(YUN_DIR, {YUN_PATH: 111})
        source = self._source(cache)
        body = await source.resolve("/hls/m1/segment_0001.ts")
        self.assertEqual(await drain(body), b"abcdefgh")
        self.assertEqual(self.yun.stream_calls, [(YUN_PATH, 111)])
        self.assertEqual(self.yun.list_calls, [])

    async def test_fsid_miss_triggers_directory_load(self):
        cache = self._cache()
        source = self._source(cache)
        body = await source.resolve("/hls/m1/segment_0001.ts")
        self.assertEqual(await drain(body), b"abcdefgh")
        self.assertEqual(self.yun.list_calls, [YUN_DIR])
        self.assertEqual(self.yun.stream_calls, [(YUN_PATH, 222)])
        self.assertEqual(await cache.get_fsid(YUN_PATH), 222)

    async def test_returns_none_when_remote_missing(self):
        self.yun.list_error = YunNotFoundError(-9, "文件不存在")
        cache = self._cache()
        self.assertIsNone(await self._source(cache).resolve("/hls/m1/segment_0001.ts"))

    async def test_other_api_errors_propagate(self):
        self.yun.list_error = YunAPIError(-6, "认证失败")
        cache = self._cache()
        with self.assertRaises(YunAPIError):
            await self._source(cache).resolve("/hls/m1/segment_0001.ts")

    async def test_content_cache_hit_skips_cloud(self):
        cache = self._cache(enabled=True)
        await cache.set(YUN_PATH, b"cached")
        body = await self._source(cache).resolve("/hls/m1/segment_0001.ts")
        self.assertEqual(await drain(body), b"cached")
        self.assertEqual(self.yun.stream_calls, [])
        self.assertEqual(self.yun.list_calls, [])

    async def test_segments_cached_when_enabled(self):
        cache = self._cache(enabled=True)
        await cache.set_fsids(YUN_DIR, {YUN_PATH: 111})
        self.yun.contents[YUN_PATH] = b"0123456789"
        body = await self._source(cache, cache_segments=True).resolve("/hls/m1/segment_0001.ts")
        await drain(body)
        self.assertEqual(await cache.get(YUN_PATH), b"0123456789")

    async def test_segments_not_cached_when_disabled(self):
        cache = self._cache(enabled=True)
        await cache.set_fsids(YUN_DIR, {YUN_PATH: 111})
        self.yun.contents[YUN_PATH] = b"0123456789"
        body = await self._source(cache, cache_segments=False).resolve("/hls/m1/segment_0001.ts")
        await drain(body)
        self.assertIsNone(await cache.get(YUN_PATH))


class DirAttemptMarkerTest(unittest.IsolatedAsyncioTestCase):
    """D5：同一作用域、同一个目录在窗口内只列一次（无论列出来有没有东西）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.yun = FakeYunService(
            files=[{"path": YUN_PATH, "fs_id": 222}],
            contents={YUN_PATH: b"abcdefgh"},
        )

    def tearDown(self):
        self._tmp.cleanup()

    def _source(self, **kwargs):
        cache = CacheService(
            fsid_store=MemoryFsidStore(), cache_dir=self._tmp.name, ttl=3600, enabled=False
        )
        return YunSource(
            yun_service=self.yun,
            cache_service=cache,
            yun_path_prefix=PREFIX,
            **kwargs,
        )

    async def test_repeated_miss_lists_only_once(self):
        source = self._source()
        await source.resolve("/hls/m1/segment_0001.ts")
        self.assertEqual(len(self.yun.list_calls), 1)
        await source.resolve("/hls/m1/segment_0001.ts")
        self.assertEqual(len(self.yun.list_calls), 1)

    async def test_missing_file_after_loaded_dir_lists_only_once(self):
        source = self._source()
        self.assertIsNone(await source.resolve("/hls/m1/nope.ts"))
        self.assertIsNone(await source.resolve("/hls/m1/nope.ts"))
        self.assertEqual(len(self.yun.list_calls), 1)

    async def test_missing_directory_is_marked_too(self):
        self.yun.list_error = YunNotFoundError(-12, "目录不存在")
        source = self._source()
        self.assertIsNone(await source.resolve("/hls/missing/segment_0001.ts"))
        self.assertIsNone(await source.resolve("/hls/missing/segment_0001.ts"))
        self.assertEqual(len(self.yun.list_calls), 1)

    async def test_transient_error_is_not_marked(self):
        self.yun.list_error = YunAPIError(-7, "限流")
        source = self._source()
        with self.assertRaises(YunAPIError):
            await source.resolve("/hls/m1/segment_0001.ts")
        with self.assertRaises(YunAPIError):
            await source.resolve("/hls/m1/segment_0001.ts")
        self.assertEqual(len(self.yun.list_calls), 2)

    async def test_expired_window_lists_again(self):
        source = self._source(dir_attempt_window=0)
        self.assertIsNone(await source.resolve("/hls/m1/nope.ts"))
        self.assertIsNone(await source.resolve("/hls/m1/nope.ts"))
        self.assertEqual(len(self.yun.list_calls), 2)

    async def test_different_directories_are_independent(self):
        source = self._source()
        self.assertIsNone(await source.resolve("/hls/m1/nope.ts"))
        self.assertIsNone(await source.resolve("/hls/m2/nope.ts"))
        self.assertEqual(sorted(self.yun.list_calls), [f"{PREFIX}/m1", f"{PREFIX}/m2"])

    async def test_marker_entries_are_bounded(self):
        from app.services.segment_source import MAX_TRACKED_DIRS

        source = self._source()
        for i in range(MAX_TRACKED_DIRS + 5):
            self.assertIsNone(await source.resolve(f"/hls/d{i}/nope.ts"))
        self.assertEqual(len(source._dir_attempts), MAX_TRACKED_DIRS)

    async def test_scope_markers_are_per_source(self):
        first = self._source(scope="s1")
        second = self._source(scope="s2")
        self.assertIsNone(await first.resolve("/hls/m1/nope.ts"))
        self.assertIsNone(await second.resolve("/hls/m1/nope.ts"))
        self.assertEqual(len(self.yun.list_calls), 2)


if __name__ == "__main__":
    unittest.main()
