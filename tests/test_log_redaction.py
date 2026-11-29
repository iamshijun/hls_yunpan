"""凭证脱敏 —— access_token 永远不落日志。

`HTTPX_LOG=true` 排障时日志会被贴到聊天窗口，所以脱敏是默认行为，不依赖调用方记得。
"""
import logging
import unittest

from app.main import create_app
from app.utils.log_redaction import RedactTokenFilter

SECRET = "1a2b3c4d5e6f7g8h9i0jSECRET"


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())

    def text(self):
        return "\n".join(self.lines)


class RedactTokenFilterTest(unittest.TestCase):
    def _filtered(self, msg, *args):
        record = logging.LogRecord(
            name="httpx", level=logging.INFO, pathname=__file__, lineno=1,
            msg=msg, args=args or None, exc_info=None,
        )
        RedactTokenFilter().filter(record)
        return record.getMessage()

    def test_masks_token_in_message(self):
        out = self._filtered(f"HTTP Request: GET https://pan.baidu.com/x?access_token={SECRET}&method=list")
        self.assertNotIn(SECRET, out)
        self.assertIn("access_token=***", out)
        self.assertIn("method=list", out)

    def test_masks_token_passed_as_args(self):
        out = self._filtered("GET %s", f"https://pan.baidu.com/x?access_token={SECRET}")
        self.assertNotIn(SECRET, out)
        self.assertIn("access_token=***", out)

    def test_masks_every_occurrence(self):
        out = self._filtered(f"?access_token={SECRET}&b=1&access_token={SECRET}2")
        self.assertNotIn(SECRET, out)
        self.assertEqual(out.count("access_token=***"), 2)

    def test_leaves_other_messages_untouched(self):
        msg = "目录 [/apps/x/m1] 加载完成，共 3 个文件"
        self.assertEqual(self._filtered(msg), msg)

    def test_returns_true_so_the_record_survives(self):
        record = logging.LogRecord("httpx", logging.INFO, __file__, 1, "x", None, None)
        self.assertTrue(RedactTokenFilter().filter(record))

    def test_keeps_args_structure_for_uvicorn_access_formatter(self):
        """uvicorn 会解包 record.args 五元组；打码不能把它变成 None。"""
        record = logging.LogRecord(
            "uvicorn.access", logging.INFO, __file__, 1,
            '%s - "%s %s HTTP/%s" %d',
            ("127.0.0.1:1", "GET", f"/hls/x/playlist.m3u8?access_token={SECRET}", "1.1", 200),
            None,
        )
        RedactTokenFilter().filter(record)
        self.assertIsInstance(record.args, tuple)
        self.assertEqual(len(record.args), 5)
        self.assertEqual(record.args[4], 200)
        self.assertNotIn(SECRET, record.args[2])
        self.assertNotIn(SECRET, record.getMessage())

    def test_dict_args_are_redacted_too(self):
        record = logging.LogRecord(
            "httpx", logging.INFO, __file__, 1, "%(url)s", ({"url": f"?access_token={SECRET}"},), None
        )
        RedactTokenFilter().filter(record)
        self.assertNotIn(SECRET, record.getMessage())
        self.assertIsInstance(record.args, dict)


class RedactionInstallationTest(unittest.TestCase):
    """create_app 必须把过滤器装到 httpx / httpcore 上（写日志的人不用记得）。"""

    def setUp(self):
        logging.disable(logging.NOTSET)
        self._httpx = logging.getLogger("httpx")
        self._old_level = self._httpx.level
        self._old_propagate = self._httpx.propagate
        self._httpx.setLevel(logging.DEBUG)
        self._httpx.propagate = False  # 不往根 handler 涋，保持测试输出干净
        self.capture = _Capture()
        self._httpx.addHandler(self.capture)

    def tearDown(self):
        self._httpx.removeHandler(self.capture)
        self._httpx.setLevel(self._old_level)
        self._httpx.propagate = self._old_propagate
        logging.disable(logging.CRITICAL)

    def test_httpx_httpcore_and_uvicorn_get_the_filter(self):
        create_app(docs_enabled=False)
        for name in ("httpx", "httpcore", "uvicorn.access", "uvicorn.error"):
            filters = logging.getLogger(name).filters
            self.assertTrue(
                any(isinstance(f, RedactTokenFilter) for f in filters),
                f"{name} 缺少脱敏过滤器",
            )

    def test_access_log_line_is_masked(self):
        """uvicorn access log 原样打印请求行，是 token 最容易泄漏的一处。"""
        create_app(docs_enabled=False)
        access = logging.getLogger("uvicorn.access")
        capture = _Capture()
        old_level, old_propagate = access.level, access.propagate
        access.setLevel(logging.INFO)
        access.propagate = False
        access.addHandler(capture)
        try:
            access.info(
                '%s - "%s %s HTTP/%s" %s',
                "127.0.0.1:1234", "GET",
                f"/hls/m1/playlist.m3u8?access_token={SECRET}", "1.1", 200,
            )
        finally:
            access.removeHandler(capture)
            access.setLevel(old_level)
            access.propagate = old_propagate
        self.assertNotIn(SECRET, capture.text())
        self.assertIn("access_token=***", capture.text())

    def test_token_written_through_httpx_logger_is_masked(self):
        create_app(docs_enabled=False)
        # create_app 会按 httpx_log 配置重置级别，这里再开到 DEBUG
        self._httpx.setLevel(logging.DEBUG)
        logging.getLogger("httpx").debug(
            "HTTP Request: GET %s", f"https://pan.baidu.com/x?access_token={SECRET}&method=list"
        )
        text = self.capture.text()
        self.assertNotIn(SECRET, text)
        self.assertIn("access_token=***", text)


if __name__ == "__main__":
    unittest.main()
