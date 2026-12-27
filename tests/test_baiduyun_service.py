"""app/services/baiduyun_service.py —— errno 分类、分页、下载链接解析。

全部通过 httpx.MockTransport 拦在网络层，不出网。
"""
import logging
import unittest

import httpx

from app.services.baiduyun_service import (
    AUTH_ERRNOS,
    NOT_FOUND_ERRNOS,
    BaiduYunService,
    YunAPIError,
    YunAuthError,
    YunNotFoundError,
    _classify_errno,
)

FILEMETA_URL = "https://pan.baidu.com/rest/2.0/xpan/multimedia"
LIST_URL = "https://pan.baidu.com/rest/2.0/xpan/file"


class ClassifyErrnoTest(unittest.TestCase):
    def test_not_found_errnos(self):
        for errno in NOT_FOUND_ERRNOS:
            self.assertIsInstance(_classify_errno(errno, "x"), YunNotFoundError)

    def test_auth_errno(self):
        for errno in AUTH_ERRNOS:
            self.assertIsInstance(_classify_errno(errno), YunAuthError)

    def test_unknown_errno_is_generic(self):
        exc = _classify_errno(-7, "限流")
        self.assertIs(type(exc), YunAPIError)
        self.assertEqual(exc.errno, -7)
        self.assertEqual(str(exc), "限流")

    def test_message_defaults_when_absent(self):
        self.assertIn("errno=-9", str(_classify_errno(-9)))

    def test_not_found_is_subclass_of_api_error(self):
        self.assertTrue(issubclass(YunNotFoundError, YunAPIError))
        self.assertTrue(issubclass(YunAuthError, YunAPIError))


class _ListHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


class DownloadLoggingTest(unittest.IsolatedAsyncioTestCase):
    """下载链接（dlink 里常带凭证）不能进日志。"""

    DLINK = "https://d.pcs.baidu.com/file/xyz?fid=1&access_token=DLINKSECRET"

    def setUp(self):
        logging.disable(logging.NOTSET)
        self.logger = logging.getLogger("app.services.baiduyun_service")
        self._old_level = self.logger.level
        self._old_propagate = self.logger.propagate
        self.logger.setLevel(logging.INFO)
        self.logger.propagate = False
        self.handler = _ListHandler()
        self.logger.addHandler(self.handler)

    def tearDown(self):
        self.logger.removeHandler(self.handler)
        self.logger.setLevel(self._old_level)
        self.logger.propagate = self._old_propagate
        logging.disable(logging.CRITICAL)

    async def test_download_does_not_log_dlink(self):
        def handler(request):
            if request.url.path.endswith("/multimedia"):
                return httpx.Response(200, json={"errno": 0, "list": [{"dlink": self.DLINK}]})
            return httpx.Response(200, content=b"bytes")

        svc = BaiduYunService(access_token="tok")
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        svc.client = client
        try:
            self.assertEqual(await svc.download_file("/x/seg.ts", fsid=1), b"bytes")
        finally:
            await client.aclose()

        joined = "\n".join(self.handler.lines)
        self.assertNotIn("DLINKSECRET", joined)
        self.assertNotIn("dlink", joined)


class BaiduYunServiceTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._closers = []

    async def asyncTearDown(self):
        for client in self._closers:
            await client.aclose()

    def _service(self, handler):
        """构造使用 MockTransport 的服务实例。"""
        svc = BaiduYunService(access_token="tok")
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        svc.client = client
        self._closers.append(client)
        return svc

    async def test_get_json_returns_payload(self):
        def handler(request):
            self.assertEqual(request.url.params["method"], "list")
            self.assertIn("Mozilla", request.headers["user-agent"])
            return httpx.Response(200, json={"errno": 0, "list": [{"path": "/a"}]})

        data = await self._service(handler)._get_json(LIST_URL, {"method": "list"})
        self.assertEqual(data["list"], [{"path": "/a"}])

    async def test_get_json_classifies_errno(self):
        def handler(request):
            return httpx.Response(200, json={"errno": -9, "errmsg": "文件不存在"})

        with self.assertRaises(YunNotFoundError):
            await self._service(handler)._get_json(LIST_URL, {})

    async def test_get_json_auth_errno(self):
        def handler(request):
            return httpx.Response(200, json={"errno": -6, "errmsg": "身份验证失败"})

        with self.assertRaises(YunAuthError):
            await self._service(handler)._get_json(LIST_URL, {})

    async def test_get_json_http_error_raises(self):
        def handler(request):
            return httpx.Response(500, text="boom")

        with self.assertRaises(httpx.HTTPStatusError):
            await self._service(handler)._get_json(LIST_URL, {})

    async def test_get_file_list_all_pages_until_short_batch(self):
        starts = []

        def handler(request):
            start = int(request.url.params["start"])
            starts.append(start)
            if start == 0:
                return httpx.Response(200, json={"errno": 0, "list": [{"i": i} for i in range(1000)]})
            return httpx.Response(200, json={"errno": 0, "list": [{"i": 1000}, {"i": 1001}]})

        files = await self._service(handler).get_file_list_all("/apps/x")
        self.assertEqual(starts, [0, 1000])
        self.assertEqual(len(files), 1002)

    async def test_get_file_list_all_stops_on_empty_page(self):
        calls = []

        def handler(request):
            calls.append(request.url.params["start"])
            return httpx.Response(200, json={"errno": 0, "list": []})

        self.assertEqual(await self._service(handler).get_file_list_all("/apps/x"), [])
        self.assertEqual(calls, ["0"])

    async def test_get_file_list_all_single_short_page(self):
        calls = []

        def handler(request):
            calls.append(1)
            return httpx.Response(200, json={"errno": 0, "list": [{"i": 0}]})

        self.assertEqual(len(await self._service(handler).get_file_list_all("/x")), 1)
        self.assertEqual(len(calls), 1)

    async def test_search_file_returns_list(self):
        def handler(request):
            self.assertEqual(request.url.params["method"], "search")
            return httpx.Response(200, json={"errno": 0, "list": [{"path": "/x/metadata.txt"}]})

        files = await self._service(handler).search_file("metadata.txt", "/x")
        self.assertEqual(files, [{"path": "/x/metadata.txt"}])

    async def test_get_file_list_forwards_order_and_desc(self):
        seen = {}

        def handler(request):
            seen.update(dict(request.url.params))
            return httpx.Response(200, json={"errno": 0, "list": []})

        await self._service(handler).get_file_list("/apps/x", start=60, limit=60,
                                                   order="time", desc=1)
        self.assertEqual(seen["order"], "time")
        self.assertEqual(seen["desc"], "1")
        self.assertEqual(seen["start"], "60")
        self.assertEqual(seen["limit"], "60")

    async def test_get_file_list_defaults_name_asc(self):
        seen = {}

        def handler(request):
            seen.update(dict(request.url.params))
            return httpx.Response(200, json={"errno": 0, "list": []})

        await self._service(handler).get_file_list("/apps/x")
        self.assertEqual(seen["order"], "name")
        self.assertEqual(seen["desc"], "0")

    async def test_search_files_pages_and_dedupes(self):
        pages = []

        def handler(request):
            page = int(request.url.params["page"])
            pages.append(page)
            if page == 1:
                items = [{"path": f"/x/d{i}"} for i in range(50)]
            elif page == 2:
                # 第 2 页含一条重复，且是短页 → 停止
                items = [{"path": "/x/d0"}, {"path": "/x/d50"}]
            else:
                items = []
            return httpx.Response(200, json={"errno": 0, "list": items})

        files = await self._service(handler).search_files("d", "/x")
        self.assertEqual(pages, [1, 2])
        self.assertEqual(len(files), 51)

    async def test_search_files_stops_when_page_ignored(self):
        calls = []

        def handler(request):
            calls.append(request.url.params["page"])
            return httpx.Response(200, json={"errno": 0,
                                             "list": [{"path": "/x/same"}] * 50})

        files = await self._service(handler).search_files("d", "/x")
        self.assertEqual(calls, ["1", "2"])
        self.assertEqual(len(files), 1)

    async def test_download_url_requires_fsid(self):
        svc = self._service(lambda request: httpx.Response(200, json={"errno": 0}))
        with self.assertRaises(ValueError):
            await svc._get_download_url("/x/seg.ts")

    async def test_download_url_from_filemetas(self):
        def handler(request):
            self.assertEqual(request.url.params["fsids"], "[42]")
            self.assertEqual(request.url.params["dlink"], "1")
            return httpx.Response(
                200, json={"errno": 0, "list": [{"dlink": "https://d.pcs.baidu.com/f?x=1"}]}
            )

        url = await self._service(handler)._get_download_url("/x/seg.ts", fsid=42)
        self.assertEqual(url, "https://d.pcs.baidu.com/f?x=1")

    async def test_download_url_empty_list_is_not_found(self):
        def handler(request):
            return httpx.Response(200, json={"errno": 0, "list": []})

        with self.assertRaises(YunNotFoundError):
            await self._service(handler)._get_download_url("/x/seg.ts", fsid=42)

    async def test_stream_download_yields_content(self):
        payload = b"segment-bytes"

        def handler(request):
            if request.url.path.endswith("/multimedia"):
                return httpx.Response(200, json={"errno": 0, "list": [{"dlink": "https://d.example/f"}]})
            return httpx.Response(200, content=payload)

        svc = self._service(handler)
        chunks = [chunk async for chunk in svc.stream_download("/x/seg.ts", fsid=1)]
        self.assertEqual(b"".join(chunks), payload)

    async def test_close_releases_client(self):
        svc = self._service(lambda request: httpx.Response(200, json={"errno": 0}))
        await svc.close()
        self.assertTrue(svc.client.is_closed)


class ForTokenTest(unittest.IsolatedAsyncioTestCase):
    """覆盖 token 用同一个客户端发请求，只换凭证。"""

    async def asyncSetUp(self):
        self.seen = []

        def handler(request):
            self.seen.append(request.url.params["access_token"])
            return httpx.Response(200, json={"errno": 0, "list": []})

        self.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        self.svc = BaiduYunService(access_token="default-tok", client=self.client)

    async def asyncTearDown(self):
        await self.client.aclose()

    def test_shares_the_same_http_client(self):
        view = self.svc.for_token("other-tok")
        self.assertIs(view.client, self.svc.client)
        self.assertEqual(view.access_token, "other-tok")
        self.assertEqual(self.svc.access_token, "default-tok")

    async def test_view_sends_the_other_token(self):
        await self.svc.for_token("other-tok").get_file_list("/apps/x")
        self.assertEqual(self.seen, ["other-tok"])

    async def test_view_close_keeps_shared_client_open(self):
        await self.svc.for_token("other-tok").close()
        self.assertFalse(self.client.is_closed)

    async def test_owner_close_closes_the_client(self):
        owner = BaiduYunService(access_token="tok")
        view = owner.for_token("other")
        await owner.close()
        self.assertTrue(view.client.is_closed)

    async def test_default_instance_owns_its_client(self):
        svc = BaiduYunService(access_token="tok")
        await svc.close()
        self.assertTrue(svc.client.is_closed)


if __name__ == "__main__":
    unittest.main()
