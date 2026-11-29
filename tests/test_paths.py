"""app/utils/paths.py —— 路径前缀剥离与本地模式判定。"""
import os
import tempfile
import unittest

from app.utils.paths import HLS_URL_PREFIX, is_local_mode, strip_hls_prefix


class StripHlsPrefixTest(unittest.TestCase):
    def test_strips_prefix(self):
        self.assertEqual(strip_hls_prefix("/hls/movie/playlist.m3u8"), "/movie/playlist.m3u8")

    def test_prefix_only_yields_empty(self):
        self.assertEqual(strip_hls_prefix("/hls"), "")

    def test_leaves_unprefixed_path_untouched(self):
        self.assertEqual(strip_hls_prefix("/movie/playlist.m3u8"), "/movie/playlist.m3u8")

    def test_only_leading_prefix_is_removed(self):
        # 路径中间出现的 /hls 不应被吃掉
        self.assertEqual(strip_hls_prefix("/hls/a/hls/b.ts"), "/a/hls/b.ts")

    def test_empty_string(self):
        self.assertEqual(strip_hls_prefix(""), "")

    def test_prefix_constant(self):
        self.assertEqual(HLS_URL_PREFIX, "/hls")


class IsLocalModeTest(unittest.TestCase):
    def test_existing_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(is_local_mode(tmp))

    def test_missing_directory(self):
        self.assertFalse(is_local_mode("/definitely/not/here"))

    def test_file_is_not_a_directory(self):
        with tempfile.NamedTemporaryFile() as fh:
            self.assertFalse(is_local_mode(fh.name))

    def test_empty_path(self):
        self.assertFalse(is_local_mode(""))

    def test_relative_directory(self):
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                self.assertTrue(is_local_mode("."))
            finally:
                os.chdir(cwd)


if __name__ == "__main__":
    unittest.main()
