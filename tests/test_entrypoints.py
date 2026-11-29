"""入口与路由表 —— 本地与 Vercel 共用同一个 app 实例，路由不能漏注册。"""
import unittest

import api.index as vercel_entry
from app.main import app

# openapi 里 :path 转换器统一呈现为 {path}
EXPECTED_PATHS = {
    "/",
    "/health",
    "/admin/httpx-log",
    "/api/catalog/{path}",
    "/hls/{path}",
    "/metadata/{path}",
}


class EntrypointTest(unittest.TestCase):
    def test_vercel_entry_exposes_same_app(self):
        self.assertIs(vercel_entry.app, app)

    def test_all_routes_registered(self):
        paths = set(app.openapi()["paths"])
        self.assertEqual(EXPECTED_PATHS - paths, set(), "缺少路由")

    def test_hls_proxy_is_get(self):
        self.assertIn("get", app.openapi()["paths"]["/hls/{path}"])

    def test_httpx_log_toggle_has_get_and_post(self):
        methods = set(app.openapi()["paths"]["/admin/httpx-log"])
        self.assertEqual({"get", "post"} - methods, set())

    def test_cors_middleware_installed(self):
        names = [m.cls.__name__ for m in app.user_middleware]
        self.assertIn("CORSMiddleware", names)

    def test_hls_proxy_error_handler_installed(self):
        from app.services.hls_proxy_service import HLSProxyError

        self.assertIn(HLSProxyError, app.exception_handlers)


if __name__ == "__main__":
    unittest.main()
