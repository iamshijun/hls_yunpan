"""app/services/baiduyun_upload.py —— 单次上传的 errno 解码 + 指数退避重试。"""
import unittest
from unittest import mock

import httpx

from app.services import baiduyun_upload as module
from app.services.baiduyun_upload import BaiduYunUploader


class UploadWithRetryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.uploader = BaiduYunUploader(access_token="tok")
        self.delays = []

    async def asyncTearDown(self):
        await self.uploader.close()

    def _patch_sleep(self):
        delays = self.delays

        async def fake_sleep(delay):
            delays.append(delay)

        return mock.patch.object(module.asyncio, "sleep", fake_sleep)

    async def test_succeeds_without_retry(self):
        calls = []

        async def attempt():
            calls.append(1)
            return {"errno": 0}

        with self._patch_sleep():
            result = await self.uploader._upload_with_retry(attempt, "a.ts", max_retries=3)
        self.assertEqual(result, {"errno": 0})
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.delays, [])

    async def test_retries_with_exponential_backoff(self):
        calls = []

        async def attempt():
            calls.append(1)
            if len(calls) < 3:
                raise RuntimeError("transient")
            return {"errno": 0}

        with self._patch_sleep():
            result = await self.uploader._upload_with_retry(attempt, "a.ts", max_retries=5)
        self.assertEqual(result, {"errno": 0})
        self.assertEqual(len(calls), 3)
        self.assertEqual(self.delays, [1, 2])

    async def test_exhausted_retries_raise(self):
        async def attempt():
            raise RuntimeError("always failing")

        with self._patch_sleep():
            with self.assertRaises(RuntimeError) as ctx:
                await self.uploader._upload_with_retry(attempt, "a.ts", max_retries=2)
        self.assertIn("Failed after 2 retries", str(ctx.exception))
        self.assertEqual(self.delays, [1, 2])

    async def test_zero_retries_runs_once(self):
        calls = []

        async def attempt():
            calls.append(1)
            raise RuntimeError("nope")

        with self._patch_sleep():
            with self.assertRaises(RuntimeError):
                await self.uploader._upload_with_retry(attempt, "a.ts", max_retries=0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.delays, [])

    async def test_http_errors_are_retried(self):
        calls = []

        async def attempt():
            calls.append(1)
            if len(calls) == 1:
                raise httpx.ConnectError("down")
            return {"errno": 0}

        with self._patch_sleep():
            result = await self.uploader._upload_with_retry(attempt, "a.ts", max_retries=2)
        self.assertEqual(result, {"errno": 0})
        self.assertEqual(self.delays, [1])

    async def test_unexpected_exception_not_retried(self):
        calls = []

        async def attempt():
            calls.append(1)
            raise KeyError("bug")

        with self._patch_sleep():
            with self.assertRaises(KeyError):
                await self.uploader._upload_with_retry(attempt, "a.ts", max_retries=3)
        self.assertEqual(len(calls), 1)


class UploadRequestTest(unittest.IsolatedAsyncioTestCase):
    def _uploader(self, handler):
        uploader = BaiduYunUploader(access_token="tok")
        uploader.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        return uploader

    async def test_success_returns_payload(self):
        def handler(request):
            self.assertEqual(request.url.params["method"], "upload")
            self.assertEqual(request.url.params["ondup"], "overwrite")
            self.assertEqual(request.url.params["path"], "/apps/x/a.ts")
            return httpx.Response(200, json={"errno": 0, "path": "/apps/x/a.ts"})

        uploader = self._uploader(handler)
        try:
            result = await uploader._upload_request(b"data", "a.ts", "/apps/x/a.ts", "overwrite")
        finally:
            await uploader.close()
        self.assertEqual(result["path"], "/apps/x/a.ts")

    async def test_api_errno_raises(self):
        def handler(request):
            return httpx.Response(200, json={"errno": -6, "errmsg": "身份验证失败"})

        uploader = self._uploader(handler)
        try:
            with self.assertRaises(RuntimeError) as ctx:
                await uploader._upload_request(b"data", "a.ts", "/apps/x/a.ts", "overwrite")
        finally:
            await uploader.close()
        self.assertIn("errno=-6", str(ctx.exception))

    async def test_http_error_raises(self):
        def handler(request):
            return httpx.Response(503, text="unavailable")

        uploader = self._uploader(handler)
        try:
            with self.assertRaises(RuntimeError) as ctx:
                await uploader._upload_request(b"data", "a.ts", "/apps/x/a.ts", "overwrite")
        finally:
            await uploader.close()
        self.assertIn("HTTP error 503", str(ctx.exception))

    async def test_upload_bytes_without_retry(self):
        def handler(request):
            return httpx.Response(200, json={"errno": 0})

        uploader = self._uploader(handler)
        try:
            result = await uploader.upload_bytes(b"data", "a.ts", "/apps/x/a.ts", max_retries=0)
        finally:
            await uploader.close()
        self.assertEqual(result["errno"], 0)


if __name__ == "__main__":
    unittest.main()
