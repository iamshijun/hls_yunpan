"""app/services/fsid_store.py —— 三种后端 + 选择优先级。"""
import json
import tempfile
import unittest
from pathlib import Path

from app.services.fsid_store import (
    DiskFsidStore,
    MemoryFsidStore,
    RedisFsidStore,
    create_fsid_store,
)

FILE_A = "/apps/movies/m1/segment_0001.ts"
FILE_B = "/apps/movies/m2/segment_0001.ts"


class MemoryFsidStoreTest(unittest.IsolatedAsyncioTestCase):
    async def test_get_after_set(self):
        store = MemoryFsidStore()
        await store.set(FILE_A, 123)
        self.assertEqual(await store.get(FILE_A), 123)

    async def test_missing_returns_none(self):
        self.assertIsNone(await MemoryFsidStore().get(FILE_A))

    async def test_set_many(self):
        store = MemoryFsidStore()
        await store.set_many({FILE_A: 1, FILE_B: 2})
        self.assertEqual(await store.get(FILE_A), 1)
        self.assertEqual(await store.get(FILE_B), 2)

    async def test_zero_ttl_expires(self):
        store = MemoryFsidStore(ttl=0)
        await store.set(FILE_A, 1)
        self.assertIsNone(await store.get(FILE_A))

    async def test_expired_entry_is_dropped(self):
        store = MemoryFsidStore(ttl=0)
        await store.set(FILE_A, 1)
        await store.get(FILE_A)
        self.assertEqual(store._data, {})


class DiskFsidStoreTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.cache_dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    async def test_get_after_set(self):
        store = DiskFsidStore(self.cache_dir)
        await store.set(FILE_A, 42)
        self.assertEqual(await store.get(FILE_A), 42)

    async def test_missing_returns_none(self):
        self.assertIsNone(await DiskFsidStore(self.cache_dir).get(FILE_A))

    async def test_persisted_across_instances(self):
        await DiskFsidStore(self.cache_dir).set(FILE_A, 7)
        # 新实例没有内存 L1，只能从磁盘读
        self.assertEqual(await DiskFsidStore(self.cache_dir).get(FILE_A), 7)

    async def test_one_json_file_per_directory(self):
        store = DiskFsidStore(self.cache_dir)
        await store.set_many({FILE_A: 1, FILE_B: 2})
        files = sorted(Path(self.cache_dir, "fsid_cache").glob("*.json"))
        self.assertEqual(len(files), 2)
        payload = json.loads(files[0].read_text())
        self.assertTrue(all(isinstance(v["fsid"], int) for v in payload.values()))

    async def test_files_in_same_directory_share_one_json(self):
        store = DiskFsidStore(self.cache_dir)
        await store.set_many({
            "/apps/movies/m1/a.ts": 1,
            "/apps/movies/m1/b.ts": 2,
        })
        files = list(Path(self.cache_dir, "fsid_cache").glob("*.json"))
        self.assertEqual(len(files), 1)
        self.assertEqual(len(json.loads(files[0].read_text())), 2)

    async def test_zero_ttl_expires(self):
        store = DiskFsidStore(self.cache_dir, ttl=0)
        await store.set(FILE_A, 1)
        self.assertIsNone(await store.get(FILE_A))

    async def test_memory_l1_serves_without_disk(self):
        store = DiskFsidStore(self.cache_dir)
        await store.set(FILE_A, 5)
        for path in Path(self.cache_dir, "fsid_cache").glob("*.json"):
            path.unlink()
        self.assertEqual(await store.get(FILE_A), 5)

    async def test_corrupt_json_does_not_raise(self):
        target = Path(self.cache_dir, "fsid_cache")
        target.mkdir(parents=True)
        store = DiskFsidStore(self.cache_dir)
        store._dir_cache_path("/apps/movies/m1").write_text("{not json")
        self.assertIsNone(await store.get(FILE_A))


class ScopeIsolationTest(unittest.IsolatedAsyncioTestCase):
    """token 作用域：不同作用域对同一路径互不可见；空作用域 = 改造前的键。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.cache_dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def _stores(self):
        fake = FakeRedis()
        redis = RedisFsidStore.__new__(RedisFsidStore)
        redis._redis = fake
        redis.ttl = 3600
        redis._l1 = MemoryFsidStore(ttl=3600)
        return {
            "memory": MemoryFsidStore(),
            "disk": DiskFsidStore(self.cache_dir),
            "redis": redis,
        }

    async def test_scopes_are_isolated(self):
        for name, store in self._stores().items():
            with self.subTest(backend=name):
                await store.set(FILE_A, 1, scope="s1")
                self.assertIsNone(await store.get(FILE_A))
                self.assertIsNone(await store.get(FILE_A, scope="s2"))
                self.assertEqual(await store.get(FILE_A, scope="s1"), 1)

    async def test_set_many_honours_scope(self):
        for name, store in self._stores().items():
            with self.subTest(backend=name):
                await store.set_many({FILE_A: 2}, scope="s1")
                self.assertIsNone(await store.get(FILE_A))
                self.assertEqual(await store.get(FILE_A, scope="s1"), 2)

    async def test_empty_scope_reuses_legacy_disk_file(self):
        store = DiskFsidStore(self.cache_dir)
        await store.set(FILE_A, 3, scope="s1")
        await store.set(FILE_A, 4)
        legacy = store._dir_cache_path("/apps/movies/m1")
        self.assertTrue(legacy.exists())
        self.assertEqual(json.loads(legacy.read_text())[FILE_A]["fsid"], 4)
        # 两个作用域 = 两份文件
        self.assertEqual(len(list(Path(self.cache_dir, "fsid_cache").glob("*.json"))), 2)

    async def test_empty_scope_reuses_legacy_redis_key(self):
        fake = FakeRedis()
        store = RedisFsidStore.__new__(RedisFsidStore)
        store._redis = fake
        store.ttl = 3600
        store._l1 = MemoryFsidStore(ttl=3600)
        await store.set(FILE_A, 9)
        self.assertIn(RedisFsidStore._dir_key("/apps/movies/m1"), fake.hashes)
        await store.set(FILE_A, 10, scope="s1")
        self.assertEqual(len(fake.hashes), 2)


class CreateFsidStoreTest(unittest.TestCase):
    def test_memory_when_cache_disabled(self):
        store = create_fsid_store(cache_enabled=False, cache_dir="/tmp/x")
        self.assertIsInstance(store, MemoryFsidStore)

    def test_disk_when_cache_enabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = create_fsid_store(cache_enabled=True, cache_dir=tmp)
            self.assertIsInstance(store, DiskFsidStore)

    def test_redis_needs_both_url_and_token(self):
        # 只有 url 没有 token 时不应选 Redis（避免本地无 upstash 包时报错）
        store = create_fsid_store(cache_enabled=False, redis_url="https://r", redis_token=None)
        self.assertIsInstance(store, MemoryFsidStore)


class FakeRedis:
    """upstash Redis 的最小替身：per-key hash + expire 记录。"""

    def __init__(self, fail=False):
        self.hashes = {}
        self.expires = []
        self.calls = []
        self.fail = fail
        self.closed = False

    async def hget(self, key, field):
        self.calls.append(("hget", key, field))
        if self.fail:
            raise RuntimeError("redis down")
        return self.hashes.get(key, {}).get(field)

    async def hset(self, key, field=None, value=None, values=None):
        self.calls.append(("hset", key, values or {field: value}))
        if self.fail:
            raise RuntimeError("redis down")
        self.hashes.setdefault(key, {}).update(values or {field: value})

    async def expire(self, key, ttl):
        self.expires.append((key, ttl))

    async def close(self):
        self.closed = True


class RedisFsidStoreTest(unittest.IsolatedAsyncioTestCase):
    """RedisFsidStore 走 Redis 替身，不联网（upstash 只在 __init__ 里延迟导入）。"""

    def _store(self, fake, ttl=3600):
        store = RedisFsidStore.__new__(RedisFsidStore)
        store._redis = fake
        store.ttl = ttl
        store._l1 = MemoryFsidStore(ttl=ttl)
        return store

    def test_dir_key_is_md5_scoped(self):
        key = RedisFsidStore._dir_key("/apps/movies/m1")
        self.assertTrue(key.startswith("fsid:"))
        self.assertEqual(key, RedisFsidStore._dir_key("/apps/movies/m1"))
        self.assertNotEqual(key, RedisFsidStore._dir_key("/apps/movies/m2"))

    async def test_set_then_get(self):
        fake = FakeRedis()
        store = self._store(fake)
        await store.set(FILE_A, 11)
        self.assertEqual(fake.expires, [(RedisFsidStore._dir_key("/apps/movies/m1"), 3600)])
        self.assertEqual(await store.get(FILE_A), 11)

    async def test_read_promotes_to_l1(self):
        fake = FakeRedis()
        fake.hashes[RedisFsidStore._dir_key("/apps/movies/m1")] = {FILE_A: "77"}
        store = self._store(fake)
        self.assertEqual(await store.get(FILE_A), 77)
        before = len(fake.calls)
        # 第二次命中 L1，不再访问 Redis
        self.assertEqual(await store.get(FILE_A), 77)
        self.assertEqual(len(fake.calls), before)

    async def test_missing_returns_none(self):
        self.assertIsNone(await self._store(FakeRedis()).get(FILE_A))

    async def test_non_numeric_value_returns_none(self):
        fake = FakeRedis()
        fake.hashes[RedisFsidStore._dir_key("/apps/movies/m1")] = {FILE_A: "not-a-number"}
        self.assertIsNone(await self._store(fake).get(FILE_A))

    async def test_read_failure_is_swallowed(self):
        self.assertIsNone(await self._store(FakeRedis(fail=True)).get(FILE_A))

    async def test_set_many_groups_by_directory(self):
        fake = FakeRedis()
        store = self._store(fake)
        await store.set_many({FILE_A: 1, FILE_B: 2})
        self.assertEqual(len(fake.hashes), 2)
        self.assertEqual(len(fake.expires), 2)
        self.assertEqual(await store.get(FILE_A), 1)
        self.assertEqual(await store.get(FILE_B), 2)

    async def test_write_failure_still_updates_l1(self):
        fake = FakeRedis(fail=True)
        store = self._store(fake)
        await store.set(FILE_A, 5)
        self.assertEqual(await store.get(FILE_A), 5)

    async def test_close_calls_underlying_close(self):
        fake = FakeRedis()
        await self._store(fake).close()
        self.assertTrue(fake.closed)


if __name__ == "__main__":
    unittest.main()
