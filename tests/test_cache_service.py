"""app/services/cache_service.py —— 内容缓存 + fsid 委托。"""
import hashlib
import tempfile
import unittest
from pathlib import Path

from app.services.cache_service import CacheService
from app.services.fsid_store import MemoryFsidStore
from tests.helpers import RecordingFsidStore

YUN_PATH = "/apps/movies/m1/segment_0001.ts"


class CacheServiceEnabledTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.cache_dir = self._tmp.name
        self.store = MemoryFsidStore()

    def tearDown(self):
        self._tmp.cleanup()

    def _service(self, **kwargs):
        return CacheService(fsid_store=self.store, cache_dir=self.cache_dir, **kwargs)

    async def test_set_then_get(self):
        svc = self._service()
        await svc.set(YUN_PATH, b"payload")
        self.assertEqual(await svc.get(YUN_PATH), b"payload")

    async def test_get_unknown_returns_none(self):
        self.assertIsNone(await self._service().get(YUN_PATH))

    async def test_cache_file_uses_two_char_shard(self):
        svc = self._service()
        await svc.set(YUN_PATH, b"x")
        path = svc._get_cache_path(YUN_PATH)
        self.assertEqual(len(path.parent.name), 2)
        self.assertTrue(path.exists())
        self.assertTrue(path.with_suffix(".meta").exists())

    async def test_different_paths_do_not_collide(self):
        svc = self._service()
        await svc.set("/a/seg.ts", b"a")
        await svc.set("/b/seg.ts", b"b")
        self.assertEqual(await svc.get("/a/seg.ts"), b"a")
        self.assertEqual(await svc.get("/b/seg.ts"), b"b")

    async def test_zero_ttl_is_never_valid(self):
        svc = self._service(ttl=0)
        await svc.set(YUN_PATH, b"x")
        self.assertFalse(await svc.is_valid(YUN_PATH))
        self.assertIsNone(await svc.get(YUN_PATH))

    async def test_missing_meta_invalidates(self):
        svc = self._service()
        await svc.set(YUN_PATH, b"x")
        svc._get_meta_path(YUN_PATH).unlink()
        self.assertIsNone(await svc.get(YUN_PATH))

    async def test_empty_content_roundtrip(self):
        svc = self._service()
        await svc.set(YUN_PATH, b"")
        self.assertEqual(await svc.get(YUN_PATH), b"")

    async def test_fsid_delegated_to_store(self):
        svc = self._service()
        self.assertIsNone(await svc.get_fsid(YUN_PATH))
        await svc.set_fsids("/apps/movies/m1", {YUN_PATH: 99})
        self.assertEqual(await svc.get_fsid(YUN_PATH), 99)
        self.assertEqual(await self.store.get(YUN_PATH), 99)

    # ---- token 作用域 ----

    async def test_empty_scope_keeps_legacy_cache_path(self):
        svc = self._service()
        self.assertEqual(svc._get_cache_path(YUN_PATH, ""), svc._get_cache_path(YUN_PATH))
        self.assertEqual(
            svc._get_cache_path(YUN_PATH, "").name,
            hashlib.md5(YUN_PATH.encode()).hexdigest(),
        )

    async def test_scope_isolates_content(self):
        svc = self._service()
        await svc.set(YUN_PATH, b"one", scope="s1")
        self.assertIsNone(await svc.get(YUN_PATH))
        self.assertIsNone(await svc.get(YUN_PATH, scope="s2"))
        self.assertEqual(await svc.get(YUN_PATH, scope="s1"), b"one")

    async def test_scope_isolates_fsid(self):
        svc = self._service()
        await svc.set_fsids("/apps/movies/m1", {YUN_PATH: 1}, scope="s1")
        self.assertIsNone(await svc.get_fsid(YUN_PATH))
        self.assertEqual(await svc.get_fsid(YUN_PATH, scope="s1"), 1)


class CacheServiceDisabledTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.cache_dir = str(Path(self._tmp.name) / "nested")

    def tearDown(self):
        self._tmp.cleanup()

    async def test_set_is_noop_and_dir_not_created(self):
        svc = CacheService(
            fsid_store=MemoryFsidStore(), cache_dir=self.cache_dir, enabled=False
        )
        await svc.set(YUN_PATH, b"payload")
        self.assertFalse(Path(self.cache_dir).exists())
        self.assertIsNone(await svc.get(YUN_PATH))

    async def test_fsid_still_works(self):
        svc = CacheService(
            fsid_store=MemoryFsidStore(), cache_dir=self.cache_dir, enabled=False
        )
        await svc.set_fsids("/apps/movies/m1", {YUN_PATH: 5})
        self.assertEqual(await svc.get_fsid(YUN_PATH), 5)


class CacheServiceCloseTest(unittest.IsolatedAsyncioTestCase):
    async def test_close_closes_fsid_store(self):
        store = RecordingFsidStore()
        svc = CacheService(fsid_store=store, cache_dir=tempfile.mkdtemp(), enabled=False)
        await svc.close()
        self.assertTrue(store.closed)


if __name__ == "__main__":
    unittest.main()
