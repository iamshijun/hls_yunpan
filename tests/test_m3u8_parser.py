"""app/utils/m3u8_parser.py —— 只剥离 #EXT-X-KEY，URI 一律原样保留。"""
import unittest

from app.utils.m3u8_parser import rewrite_m3u8

PLAYLIST = """#EXTM3U
#EXT-X-VERSION:3
#EXT-X-TARGETDURATION:10
#EXT-X-KEY:METHOD=AES-128,URI="https://example.com/key"
#EXTINF:10.0,
segment_0001.ts
#EXT-X-ENDLIST
"""


class RewriteM3u8Test(unittest.TestCase):
    def test_strips_key_line_by_default(self):
        out = rewrite_m3u8(PLAYLIST.encode()).decode()
        self.assertNotIn("#EXT-X-KEY", out)
        self.assertIn("segment_0001.ts", out)
        self.assertIn("#EXTM3U", out)

    def test_keeps_key_line_when_requested(self):
        out = rewrite_m3u8(PLAYLIST.encode(), keep_key=True).decode()
        self.assertIn('#EXT-X-KEY:METHOD=AES-128,URI="https://example.com/key"', out)

    def test_uris_are_not_rewritten(self):
        # 相对路径、绝对路径、协议相对路径都保持原样（前缀无关）
        src = (
            "#EXTM3U\n"
            "variant/index.m3u8\n"
            "https://cdn.example.com/abs/seg.ts\n"
            "//cdn.example.com/pr/seg.ts\n"
            "#EXT-X-MAP:URI=\"init.mp4\"\n"
        )
        out = rewrite_m3u8(src.encode()).decode()
        self.assertIn("variant/index.m3u8", out)
        self.assertIn("https://cdn.example.com/abs/seg.ts", out)
        self.assertIn("//cdn.example.com/pr/seg.ts", out)
        self.assertIn('#EXT-X-MAP:URI="init.mp4"', out)

    def test_undecodable_bytes_returned_unchanged(self):
        payload = b"\xff\xfe\x00binary"
        self.assertIs(rewrite_m3u8(payload), payload)

    def test_key_line_with_leading_whitespace_is_removed(self):
        src = "#EXTM3U\n  #EXT-X-KEY:METHOD=AES-128,URI=\"k\"\nseg.ts\n"
        out = rewrite_m3u8(src.encode()).decode()
        self.assertNotIn("EXT-X-KEY", out)

    def test_other_ext_x_lines_survive(self):
        src = "#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:0\n#EXT-X-PLAYLIST-TYPE:VOD\nseg.ts\n"
        self.assertEqual(rewrite_m3u8(src.encode()).decode(), src)

    def test_empty_playlist(self):
        self.assertEqual(rewrite_m3u8(b""), b"")

    def test_output_is_bytes(self):
        self.assertIsInstance(rewrite_m3u8(PLAYLIST.encode()), bytes)


if __name__ == "__main__":
    unittest.main()
