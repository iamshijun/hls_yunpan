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


class TokenInjectionTest(unittest.TestCase):
    """覆盖 token 必须出现在每一条 URI 上，否则第二个分片就失效。"""

    TOKEN = "over-ride-token"
    QUERY = "?access_token=over-ride-token"

    def _inject(self, src, **kwargs):
        return rewrite_m3u8(src.encode(), access_token=self.TOKEN, **kwargs).decode()

    def test_segment_lines_get_the_token(self):
        out = self._inject("#EXTM3U\n#EXTINF:10.0,\nsegment_0001.ts\n")
        self.assertIn("segment_0001.ts?access_token=over-ride-token", out)

    def test_existing_query_uses_ampersand(self):
        out = self._inject("#EXTM3U\nseg.ts?foo=1\n")
        self.assertIn("seg.ts?foo=1&access_token=over-ride-token", out)

    def test_variant_uri_lines_get_the_token(self):
        out = self._inject("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=800000\nvariant/index.m3u8\n")
        self.assertIn("variant/index.m3u8?access_token=over-ride-token", out)

    def test_ext_x_map_uri_gets_the_token(self):
        out = self._inject('#EXTM3U\n#EXT-X-MAP:URI="init.mp4"\n')
        self.assertIn('#EXT-X-MAP:URI="init.mp4?access_token=over-ride-token"', out)

    def test_ext_x_map_with_query_uses_ampersand(self):
        out = self._inject('#EXTM3U\n#EXT-X-MAP:URI="init.mp4?x=1"\n')
        self.assertIn('URI="init.mp4?x=1&access_token=over-ride-token"', out)

    def test_ext_x_media_uri_gets_the_token_but_other_attrs_do_not(self):
        src = '#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",URI="audio.m3u8"\n'
        out = self._inject(src)
        self.assertIn('URI="audio.m3u8?access_token=over-ride-token"', out)
        self.assertIn('GROUP-ID="aud"', out)
        self.assertNotIn('GROUP-ID="aud?access_token', out)

    def test_iframe_stream_inf_uri_gets_the_token(self):
        src = '#EXTM3U\n#EXT-X-I-FRAME-STREAM-INF:BANDWIDTH=1,URI="iframes.m3u8"\n'
        self.assertIn('URI="iframes.m3u8?access_token=over-ride-token"', self._inject(src))

    def test_absolute_uris_are_left_alone(self):
        src = (
            "#EXTM3U\n"
            "https://cdn.example.com/abs/seg.ts\n"
            "http://cdn.example.com/seg.ts\n"
            "//cdn.example.com/pr/seg.ts\n"
        )
        out = self._inject(src)
        self.assertIn("https://cdn.example.com/abs/seg.ts\n", out)
        self.assertIn("http://cdn.example.com/seg.ts\n", out)
        self.assertIn("//cdn.example.com/pr/seg.ts\n", out)

    def test_token_is_percent_encoded(self):
        out = rewrite_m3u8(b"#EXTM3U\nseg.ts\n", access_token="a b&c").decode()
        self.assertIn("access_token=a%20b%26c", out)

    def test_no_token_leaves_output_identical(self):
        src = '#EXTM3U\n#EXT-X-MAP:URI="init.mp4"\nseg.ts?foo=1\n'
        self.assertEqual(
            rewrite_m3u8(src.encode(), access_token=None),
            rewrite_m3u8(src.encode()),
        )
        self.assertNotIn("access_token", rewrite_m3u8(src.encode()).decode())

    def test_empty_token_injects_nothing(self):
        self.assertNotIn("access_token", rewrite_m3u8(b"#EXTM3U\nseg.ts\n", access_token="").decode())

    def test_key_line_is_still_stripped_and_not_injected(self):
        src = '#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="https://e.com/key"\nseg.ts\n'
        out = self._inject(src)
        self.assertNotIn("EXT-X-KEY", out)
        self.assertIn("seg.ts?access_token=over-ride-token", out)

    def test_crlf_line_endings_preserved(self):
        out = rewrite_m3u8(b"#EXTM3U\r\nseg.ts\r\n", access_token=self.TOKEN).decode()
        self.assertIn("seg.ts?access_token=over-ride-token\r", out)

    def test_undecodable_bytes_returned_unchanged_even_with_token(self):
        payload = b"\xff\xfe\x00binary"
        self.assertIs(rewrite_m3u8(payload, access_token=self.TOKEN), payload)


if __name__ == "__main__":
    unittest.main()
