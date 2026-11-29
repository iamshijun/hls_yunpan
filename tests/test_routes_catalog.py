"""/api/catalog/{path} 代理 —— 上游 base 只能来自配置，客户端不可覆盖。"""
import asyncio
import unittest
from unittest import mock

import httpx

from config.settings import settings
from tests.helpers import make_client, make_http_client

BASE = "http://catalog.test"
TOKEN = "secret-token"


class CatalogProxyTest(unittest.TestCase):
    def setUp(self):
        self.requests = []

        def handler(request):
            self.requests.append(request)
            return httpx.Response(
                200, json={"echo": request.url.params.get("q")}, headers={"content-type": "application/json"}
            )

        self.client_http = make_http_client(handler)
        self.client = make_client(http_client=self.client_http)
        self._patches = [
            mock.patch.object(settings, "catalog_api_base", BASE),
            mock.patch.object(settings, "catalog_api_token", None),
        ]
        for patch in self._patches:
            patch.start()

    def tearDown(self):
        asyncio.run(self.client_http.aclose())
        for patch in self._patches:
            patch.stop()

    def test_forwards_path_and_params(self):
        response = self.client.get("/api/catalog/movies?q=hello&page=2")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"echo": "hello"})
        url = self.requests[0].url
        self.assertEqual(url.host, "catalog.test")
        self.assertEqual(url.path, "/movies")
        self.assertEqual(url.params.get("page"), "2")

    def test_base_param_is_stripped(self):
        self.client.get("/api/catalog/movies?q=x&_base=http://evil.test")
        url = self.requests[0].url
        self.assertNotIn("_base", url.params)
        self.assertEqual(url.host, "catalog.test")

    def test_no_auth_header_without_token(self):
        self.client.get("/api/catalog/movies")
        self.assertNotIn("authorization", self.requests[0].headers)

    def test_bearer_token_forwarded(self):
        with mock.patch.object(settings, "catalog_api_token", TOKEN):
            self.client.get("/api/catalog/movies")
        self.assertEqual(self.requests[0].headers["authorization"], f"Bearer {TOKEN}")

    def test_upstream_status_and_content_type_passed_through(self):
        def handler(request):
            return httpx.Response(404, json={"detail": "nope"}, headers={"content-type": "application/json"})

        client = make_client(http_client=make_http_client(handler))
        response = client.get("/api/catalog/movies")
        self.assertEqual(response.status_code, 404)
        self.assertIn("application/json", response.headers["content-type"])

    def test_connect_error_is_502(self):
        def handler(request):
            raise httpx.ConnectError("no route", request=request)

        client = make_client(http_client=make_http_client(handler))
        response = client.get("/api/catalog/movies")
        self.assertEqual(response.status_code, 502)
        self.assertIn("目录 API 不可达", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()
