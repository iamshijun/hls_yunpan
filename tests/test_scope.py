"""app/services/scope.py —— 作用域前缀是缓存键的第一段。

空作用域必须逐字节沿用改造前的键，否则现有磁盘 / Redis 缓存整片失效。
"""
import hashlib
import unittest

from app.services.scope import scoped_key

PATH = "/apps/movies/m1/segment_0001.ts"


class ScopedKeyTest(unittest.TestCase):
    def test_empty_scope_keeps_path_verbatim(self):
        self.assertEqual(scoped_key("", PATH), PATH)

    def test_none_scope_keeps_path_verbatim(self):
        self.assertEqual(scoped_key(None, PATH), PATH)

    def test_scope_is_prefixed(self):
        self.assertEqual(scoped_key("ab12cd34", PATH), f"ab12cd34:{PATH}")

    def test_different_scopes_do_not_collide(self):
        self.assertNotEqual(scoped_key("a", PATH), scoped_key("b", PATH))

    def test_scoped_path_matches_legacy_disk_layout_when_empty(self):
        # 缓存目录分片是 md5(键) → 空作用域下必须与改造前同一个文件
        self.assertEqual(
            hashlib.md5(scoped_key("", PATH).encode()).hexdigest(),
            hashlib.md5(PATH.encode()).hexdigest(),
        )


if __name__ == "__main__":
    unittest.main()
