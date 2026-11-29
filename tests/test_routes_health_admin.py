"""/health、/、/admin/httpx-log 路由。"""
import logging
import unittest

from config.settings import settings
from tests.helpers import make_client


class HealthRoutesTest(unittest.TestCase):
    def setUp(self):
        self.client = make_client()

    def test_health(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["service"], settings.app_name)

    def test_root_lists_endpoints(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["version"], settings.app_version)
        self.assertIn("hls_proxy", payload["endpoints"])


class HttpxLogToggleTest(unittest.TestCase):
    def setUp(self):
        self.client = make_client()
        self._saved = {
            name: logging.getLogger(name).level for name in ("httpx", "httpcore")
        }

    def tearDown(self):
        for name, level in self._saved.items():
            logging.getLogger(name).setLevel(level)

    def test_toggle_on_and_off(self):
        self.assertTrue(self.client.post("/admin/httpx-log?enable=true").json()["httpx_log_enabled"])
        self.assertEqual(logging.getLogger("httpx").level, logging.DEBUG)
        self.assertEqual(logging.getLogger("httpcore").level, logging.DEBUG)

        self.assertFalse(self.client.post("/admin/httpx-log?enable=false").json()["httpx_log_enabled"])
        self.assertEqual(logging.getLogger("httpx").level, logging.WARNING)
        self.assertEqual(logging.getLogger("httpcore").level, logging.WARNING)

    def test_get_reflects_state(self):
        self.client.post("/admin/httpx-log?enable=true")
        self.assertTrue(self.client.get("/admin/httpx-log").json()["httpx_log_enabled"])

    def test_enable_param_required(self):
        self.assertEqual(self.client.post("/admin/httpx-log").status_code, 422)


class ServiceNotInitializedTest(unittest.TestCase):
    """未跑 lifespan 时依赖注入应报 500 而不是崩溃。"""

    def setUp(self):
        self.client = make_client()

    def test_hls_returns_500(self):
        response = self.client.get("/hls/m1/segment_0001.ts")
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["detail"], "服务未初始化")

    def test_metadata_returns_500(self):
        response = self.client.get("/metadata/m1")
        self.assertEqual(response.status_code, 500)

    def test_catalog_returns_500(self):
        response = self.client.get("/api/catalog/movies")
        self.assertEqual(response.status_code, 500)


class DocsDisabledTest(unittest.TestCase):
    """create_app(docs_enabled=False) 时不暴露 /docs 与 /redoc。"""

    def test_docs_routes_absent(self):
        client = make_client()
        self.assertEqual(client.get("/docs").status_code, 404)
        self.assertEqual(client.get("/redoc").status_code, 404)


if __name__ == "__main__":
    unittest.main()
