"""测试共用构件。

约定（与工作区其他服务一致）：stdlib unittest，不引入 pytest。
TestClient 在 `with` 之外使用不会触发 lifespan，因此路由测试
直接往 `app.state` 注入替身服务，不触碰真实网盘 / .env。
"""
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
    """

    def __init__(
        self,
        files=None,
        contents=None,
        list_error=None,
        stream_error=None,
        search_error=None,
    ):
        self.files = files or []
        self.contents = contents or {}  # {yun_path: bytes}
        self.list_error = list_error
        self.stream_error = stream_error
        self.search_error = search_error
        self.list_calls = []
        self.stream_calls = []
        self.download_calls = []
        self.search_calls = []

    async def get_file_list_all(self, path="/"):
        self.list_calls.append(path)
        if self.list_error is not None:
            raise self.list_error
        return self.files

    async def stream_download(self, file_path, fsid=None):
        self.stream_calls.append((file_path, fsid))
        if self.stream_error is not None:
            raise self.stream_error
        data = self.contents.get(file_path, b"")
        # 切成小片，验证流式拼接而不是整块透传
        for i in range(0, len(data), 4):
            yield data[i:i + 4]

    async def download_file(self, file_path, fsid=None):
        self.download_calls.append(file_path)
        return self.contents[file_path]

    async def search_file(self, key, dir_path="/"):
        self.search_calls.append((key, dir_path))
        if self.search_error is not None:
            raise self.search_error
        return self.files


class StubCacheService:
    """CacheService 的替身：固定返回值 + 记录调用。"""

    def __init__(self, content=None, fsid=None):
        self.content = content
        self.fsid = fsid
        self.set_calls = []
        self.set_fsids_calls = []

    async def get(self, path):
        return self.content

    async def set(self, path, content):
        self.set_calls.append((path, content))

    async def get_fsid(self, path):
        return self.fsid

    async def set_fsids(self, dir_path, fsid_map):
        self.set_fsids_calls.append((dir_path, fsid_map))


class RecordingFsidStore(FsidStore):
    """记录 close 调用、按内存字典工作的 FsidStore。"""

    def __init__(self):
        self.data = {}
        self.closed = False

    async def get(self, file_path):
        return self.data.get(file_path)

    async def set(self, file_path, fsid):
        self.data[file_path] = fsid

    async def set_many(self, fsid_map):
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
