"""测试共用构件。

约定（与工作区其他服务一致）：stdlib unittest，不引入 pytest。
TestClient 在 `with` 之外使用不会触发 lifespan，因此路由测试
直接往 `app.state` 注入替身服务，不触碰真实网盘 / .env。
"""
import copy
import warnings

# starlette 1.6 对 httpx0.27 的 testclient 发出弃用警告，与测试无关，静音
warnings.filterwarnings(
    "ignore", message="Using `httpx` with `starlette.testclient` is deprecated"
)

import logging

import httpx
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.fsid_store import FsidStore

# 测试输出只看结论：业务日志（含 exc_info 的 traceback）一律不打印。
# 调试单个用例时把它改回 logging.NOTSET 即可。
logging.disable(logging.CRITICAL)


class FakeYunService:
    """BaiduYunService 的替身：目录列表 / 流式下载 / 搜索 / 下载。

    list_error 作用在 get_file_list_all，search_error 作用在 search_file；
    注意 stream_download 是 async generator，异常在迭代时抛出，与真实实现时序一致。

    `for_token` 返回共享同一份状态（含 token_log）的视图，因此断言可以直接看
    上游到底拿着哪个 token 发起了调用。
    """

    def __init__(
        self,
        files=None,
        contents=None,
        list_error=None,
        stream_error=None,
        search_error=None,
        access_token=None,
        files_by_token=None,
        contents_by_token=None,
        list_error_by_token=None,
        stream_error_by_token=None,
        search_error_by_token=None,
    ):
        self.files = files or []
        self.contents = contents or {}  # {yun_path: bytes}
        self.list_error = list_error
        self.stream_error = stream_error
        self.search_error = search_error
        self.access_token = access_token
        # 按 token 区分行为（token 池探测用）：记了就只看本 token 的，没记就用全局
        self.files_by_token = files_by_token
        self.contents_by_token = contents_by_token
        self.list_error_by_token = list_error_by_token
        self.stream_error_by_token = stream_error_by_token
        self.search_error_by_token = search_error_by_token
        self.list_calls = []
        self.list_page_calls = []
        self.stream_calls = []
        self.download_calls = []
        self.search_calls = []
        self.token_log = []  # [(方法名, 当时的 access_token)]

    def _pick(self, mapping, default):
        """按当前 token 取值；未配置映射时用全局默认。"""
        if mapping is None:
            return default
        return mapping.get(self.access_token)

    def for_token(self, access_token):
        """共享请求状态、换一个凭证的视图（对应 BaiduYunService.for_token）。"""
        view = copy.copy(self)
        view.access_token = access_token
        return view

    async def get_file_list_all(self, path="/"):
        self.list_calls.append(path)
        self.token_log.append(("list", self.access_token))
        error = self._pick(self.list_error_by_token, self.list_error)
        if error is not None:
            raise error
        return self._pick(self.files_by_token, self.files) or []

    async def get_file_list(self, path="/", start=0, limit=1000, order="name", desc=0):
        """分页列表替身：按 order/desc 排好后切片（对应百度 list 接口的语义）。"""
        self.list_page_calls.append((path, start, limit, order, desc))
        self.token_log.append(("list_page", self.access_token))
        error = self._pick(self.list_error_by_token, self.list_error)
        if error is not None:
            raise error
        files = list(self._pick(self.files_by_token, self.files) or [])
        if order == "time":
            def key(item):
                for k in ("server_mtime", "local_mtime", "mtime"):
                    v = item.get(k)
                    if isinstance(v, int) and not isinstance(v, bool) and v > 0:
                        return v
                return 0
            files.sort(key=key, reverse=bool(desc))
        else:
            files.sort(key=lambda it: it.get("server_filename") or "", reverse=bool(desc))
        return files[start:start + limit]

    async def stream_download(self, file_path, fsid=None):
        self.stream_calls.append((file_path, fsid))
        self.token_log.append(("stream", self.access_token))
        error = self._pick(self.stream_error_by_token, self.stream_error)
        if error is not None:
            raise error
        contents = self._pick(self.contents_by_token, self.contents) or {}
        data = contents.get(file_path, b"")
        # 切成小片，验证流式拼接而不是整块透传
        for i in range(0, len(data), 4):
            yield data[i:i + 4]

    async def download_file(self, file_path, fsid=None):
        self.download_calls.append(file_path)
        self.token_log.append(("download", self.access_token))
        contents = self._pick(self.contents_by_token, self.contents) or {}
        return contents[file_path]

    async def search_file(self, key, dir_path="/"):
        self.search_calls.append((key, dir_path))
        self.token_log.append(("search", self.access_token))
        error = self._pick(self.search_error_by_token, self.search_error)
        if error is not None:
            raise error
        return self._pick(self.files_by_token, self.files) or []

    async def search_files(self, key, dir_path="/", *, recursion=1, page_size=50, max_pages=20):
        self.search_calls.append((key, dir_path))
        self.token_log.append(("search", self.access_token))
        error = self._pick(self.search_error_by_token, self.search_error)
        if error is not None:
            raise error
        return self._pick(self.files_by_token, self.files) or []


class StubCacheService:
    """CacheService 的替身：固定返回值 + 记录调用。"""

    def __init__(self, content=None, fsid=None):
        self.content = content
        self.fsid = fsid
        self.set_calls = []
        self.set_fsids_calls = []

    async def get(self, path, scope=""):
        return self.content

    async def set(self, path, content, scope=""):
        self.set_calls.append((path, content))

    async def get_fsid(self, path, scope=""):
        return self.fsid

    async def set_fsids(self, dir_path, fsid_map, scope=""):
        self.set_fsids_calls.append((dir_path, fsid_map))


class RecordingFsidStore(FsidStore):
    """记录 close 调用、按内存字典工作的 FsidStore。"""

    def __init__(self):
        self.data = {}
        self.closed = False

    async def get(self, file_path, scope=""):
        return self.data.get(file_path)

    async def set(self, file_path, fsid, scope=""):
        self.data[file_path] = fsid

    async def set_many(self, fsid_map, scope=""):
        self.data.update(fsid_map)

    async def close(self):
        self.closed = True


def make_client(**state):
    """构建一个注入了替身服务的 TestClient（不跑 lifespan）。"""
    app = create_app(docs_enabled=False)
    for name, value in state.items():
        setattr(app.state, name, value)
    return TestClient(app)


def make_http_client(handler, timeout=5.0):
    """用 httpx.MockTransport 构建共享客户端（替代 lifespan 里的真实客户端）。"""
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=timeout)
