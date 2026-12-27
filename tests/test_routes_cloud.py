"""/cloud/movies 路由与 CloudMovieService：分页 / 排序 / 搜索 / 孤儿兜底详情。"""
import unittest

import httpx

from app.services.baiduyun_service import YunAPIError, YunAuthError, YunNotFoundError
from app.services.cloud_service import CloudMovieService
from tests.helpers import FakeYunService, make_client

PREFIX = "/apps/asitanokibou/movies"


def dir_item(name, mtime=None, parent=PREFIX, isdir=1):
    item = {
        "isdir": isdir,
        "server_filename": name,
        "path": f"{parent}/{name}",
    }
    if mtime is not None:
        item["server_mtime"] = mtime
    return item


def make_service(files=None, **fake_kwargs):
    fake_kwargs.setdefault("access_token", "tok")
    yun = FakeYunService(files=files or [], **fake_kwargs)
    service = CloudMovieService(yun_service=yun, yun_path_prefix=PREFIX)
    return service, yun


class CloudListBrowseTest(unittest.TestCase):
    def test_browse_uses_baidu_paging_params_and_filters_dirs(self):
        files = [
            dir_item("B-002", 200),
            dir_item("A-001", 100),
            {"isdir": 0, "server_filename": "note.txt", "path": f"{PREFIX}/note.txt"},
        ]
        service, yun = make_service(files)
        client = make_client(cloud_service=service)

        resp = client.get("/cloud/movies", params={"page": 1, "size": 2, "sort": "time", "order": "desc"})
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(yun.list_page_calls, [(PREFIX, 0, 2, "time", 1)])
        self.assertEqual(body["sort"], "time")
        self.assertEqual(body["order"], "desc")
        self.assertEqual(body["data"], [
            {"fan_code": "B-002", "mtime": 200},
            {"fan_code": "A-001", "mtime": 100},
        ])
        # 原始页返回满 size → 可能还有更多
        self.assertTrue(body["has_more"])

    def test_short_raw_page_means_no_more(self):
        service, _ = make_service([dir_item("A-001", 100)])
        client = make_client(cloud_service=service)
        body = client.get("/cloud/movies", params={"size": 60}).json()
        self.assertFalse(body["has_more"])

    def test_page_offset_and_name_asc(self):
        service, yun = make_service([dir_item(f"M-{i}", i) for i in range(5)])
        client = make_client(cloud_service=service)
        body = client.get("/cloud/movies", params={
            "page": 2, "size": 2, "sort": "name", "order": "asc",
        }).json()
        self.assertEqual(yun.list_page_calls, [(PREFIX, 2, 2, "name", 0)])
        self.assertEqual([d["fan_code"] for d in body["data"]], ["M-2", "M-3"])
        self.assertTrue(body["has_more"])

    def test_invalid_sort_and_order_fall_back_to_natural(self):
        service, yun = make_service([dir_item("A-001", 1)])
        client = make_client(cloud_service=service)
        body = client.get("/cloud/movies", params={"sort": "size", "order": "sideways"}).json()
        self.assertEqual(body["sort"], "time")
        self.assertEqual(body["order"], "desc")
        self.assertEqual(yun.list_page_calls[0][3:5], ("time", 1))

        body = client.get("/cloud/movies", params={"sort": "name"}).json()
        self.assertEqual(body["sort"], "name")
        self.assertEqual(body["order"], "asc")
        self.assertEqual(yun.list_page_calls[1][3:5], ("name", 0))

    def test_missing_mtime_is_none(self):
        service, _ = make_service([dir_item("A-001")])
        client = make_client(cloud_service=service)
        body = client.get("/cloud/movies").json()
        self.assertEqual(body["data"], [{"fan_code": "A-001", "mtime": None}])


class CloudSearchTest(unittest.TestCase):
    def test_search_keeps_only_direct_child_dirs_matching_substring(self):
        files = [
            dir_item("ABC-123", 100),
            dir_item("abc-999", 300),
            dir_item("XYZ-001", 200),
            dir_item("ABC-123", 100),
            dir_item("ABC-nested", 400, parent=f"{PREFIX}/ABC-123"),
            dir_item("ABC-file", 500, isdir=0),
        ]
        service, yun = make_service(files)
        client = make_client(cloud_service=service)

        body = client.get("/cloud/movies", params={
            "q": "Abc", "sort": "time", "order": "desc",
        }).json()
        self.assertEqual(yun.search_calls, [("Abc", PREFIX)])
        self.assertEqual([d["fan_code"] for d in body["data"]], ["abc-999", "ABC-123"])
        self.assertEqual(body["q"], "Abc")
        self.assertFalse(body["has_more"])

    def test_search_name_sort_and_pagination(self):
        files = [dir_item(n, i) for i, n in enumerate(["M-C", "M-A", "M-B", "M-D"])]
        service, _ = make_service(files)
        client = make_client(cloud_service=service)

        body = client.get("/cloud/movies", params={
            "q": "m-", "sort": "name", "order": "desc", "page": 1, "size": 2,
        }).json()
        self.assertEqual([d["fan_code"] for d in body["data"]], ["M-D", "M-C"])
        self.assertTrue(body["has_more"])

        body = client.get("/cloud/movies", params={
            "q": "m-", "sort": "name", "order": "desc", "page": 2, "size": 2,
        }).json()
        self.assertEqual([d["fan_code"] for d in body["data"]], ["M-B", "M-A"])
        self.assertFalse(body["has_more"])

    def test_search_time_sort_puts_missing_mtime_last_in_both_directions(self):
        files = [
            dir_item("M-none"),
            dir_item("M-old", 10),
            dir_item("M-new", 20),
        ]
        service, _ = make_service(files)
        client = make_client(cloud_service=service)

        desc = client.get("/cloud/movies", params={
            "q": "M-", "sort": "time", "order": "desc",
        }).json()
        self.assertEqual([d["fan_code"] for d in desc["data"]], ["M-new", "M-old", "M-none"])

        asc = client.get("/cloud/movies", params={
            "q": "M-", "sort": "time", "order": "asc",
        }).json()
        self.assertEqual([d["fan_code"] for d in asc["data"]], ["M-old", "M-new", "M-none"])


class CloudDetailTest(unittest.TestCase):
    def setUp(self):
        self.service, _ = make_service([])
        self.client = make_client(cloud_service=self.service)

    def test_returns_server_built_playback_url(self):
        resp = self.client.get("/cloud/movies/ABC-123")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {
            "fan_code": "ABC-123",
            "playback_url": "/hls/ABC-123/playlist.m3u8",
        })

    def test_encodes_fan_code_in_url(self):
        resp = self.client.get("/cloud/movies/ABC 123")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["playback_url"], "/hls/ABC%20123/playlist.m3u8")

    def test_rejects_path_traversal_codes(self):
        from urllib.parse import quote
        # 路由层能送到的非法番号（反斜杠）→ 400
        resp = self.client.get("/cloud/movies/" + quote("a\\b", safe=""))
        self.assertEqual(resp.status_code, 400)
        # 服务层校验挡掉全部路径分隔符 / 点目录（斜杠与点路径会被 HTTP 客户端/路由先归一化）
        from app.services.cloud_service import validate_fan_code
        for code in ("", ".", "..", "a/b", "a\\b"):
            with self.assertRaises(ValueError):
                validate_fan_code(code)
        # 空番号路径不会返回单个影片的播放地址
        self.assertIn(self.client.get("/cloud/movies/").status_code, (200, 307, 404))


class CloudErrorsTest(unittest.TestCase):
    def test_missing_token_is_503(self):
        service = CloudMovieService(yun_service=FakeYunService(access_token=None),
                                    yun_path_prefix=PREFIX)
        client = make_client(cloud_service=service)
        resp = client.get("/cloud/movies")
        self.assertEqual(resp.status_code, 503)
        self.assertIn("access_token", resp.json()["detail"])

    def test_auth_error_is_502(self):
        service, _ = make_service(list_error=YunAuthError(-6, "失效"))
        client = make_client(cloud_service=service)
        resp = client.get("/cloud/movies")
        self.assertEqual(resp.status_code, 502)
        self.assertIn("凭证", resp.json()["detail"])

    def test_not_found_is_404(self):
        service, _ = make_service(list_error=YunNotFoundError(-12, "目录不存在"))
        client = make_client(cloud_service=service)
        self.assertEqual(client.get("/cloud/movies").status_code, 404)

    def test_api_error_is_502(self):
        service, _ = make_service(list_error=YunAPIError(-7, "别的错误"))
        client = make_client(cloud_service=service)
        resp = client.get("/cloud/movies")
        self.assertEqual(resp.status_code, 502)
        self.assertIn("网盘服务不可用", resp.json()["detail"])

    def test_httpx_error_is_502(self):
        service, _ = make_service(list_error=httpx.ConnectError("dns fail"))
        client = make_client(cloud_service=service)
        resp = client.get("/cloud/movies")
        self.assertEqual(resp.status_code, 502)
        self.assertIn("网盘服务不可用", resp.json()["detail"])

    def test_search_error_is_502(self):
        service, _ = make_service(search_error=YunAPIError(-7, "boom"))
        client = make_client(cloud_service=service)
        resp = client.get("/cloud/movies", params={"q": "abc"})
        self.assertEqual(resp.status_code, 502)

    def test_route_without_service_is_500(self):
        client = make_client()
        self.assertEqual(client.get("/cloud/movies").status_code, 500)
