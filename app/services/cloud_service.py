"""云盘维度的影片目录列表服务。

数据源是网盘根（YUN_PATH_PREFIX）下的一级目录，目录名即番号。不缓存整轮目录：

- 浏览走百度 list 接口的 `order` / `desc` / `start` / `limit` 服务端分页；
- 搜索走百度 search 接口，只保留根下的直接子目录，再按当前 `sort` / `order` 排序后分页。

`fan_code` 保留网盘原文（与 movie_admin / Android 的目录口径一致），不做 NFKC 归一。
"""
from __future__ import annotations

from typing import Any, Sequence
from urllib.parse import quote

from ..utils.paths import HLS_URL_PREFIX

SORTS = ("time", "name")
NATURAL_ORDER = {"time": "desc", "name": "asc"}
DEFAULT_SIZE = 60
MAX_SIZE = 200

#: 百度 search 接口单页条数与最多翻页数（去重后上限约 1000 条）
SEARCH_PAGE_SIZE = 50
SEARCH_MAX_PAGES = 20


def entry_mtime(item: dict) -> int | None:
    """取网盘条目的修改时间；不同响应字段名不一，都没有则 None（不瞎判）。"""
    for key in ("server_mtime", "local_mtime", "mtime"):
        value = item.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
    return None


def token_label(index: int) -> str:
    """暴露给前端的 token 匿名标签：只给位置，不含凭证。"""
    return f"token#{index}"


def parse_token_index(raw: str | None, count: int) -> int:
    """把 ?token= 解析成 1 起始序号；省略 / 空串 = 默认第 1 个。非法或越界抛 ValueError。"""
    text = (raw or "").strip()
    if not text:
        return 1
    if not text.isdigit():
        raise ValueError("token 序号不存在")
    index = int(text)
    if index < 1 or index > count:
        raise ValueError(f"token 序号不存在（当前共 {count} 个账号）")
    return index


def normalize_sort(raw: str | None) -> str:
    value = (raw or "").strip().lower()
    return value if value in SORTS else "time"


def normalize_order(raw: str | None, sort: str) -> str:
    value = (raw or "").strip().lower()
    if value in ("asc", "desc"):
        return value
    return NATURAL_ORDER[sort]


def validate_fan_code(fan_code: str) -> str:
    """校验番号能否当网盘目录名用（直接进播放地址），不合法抛 ValueError。"""
    if not fan_code:
        raise ValueError("番号不能为空")
    if fan_code in (".", "..") or "/" in fan_code or "\\" in fan_code:
        raise ValueError(f"非法番号 {fan_code!r}:不能含路径分隔符,也不能是 . 或 ..")
    return fan_code


def playback_url_for(fan_code: str) -> str:
    """服务端拼好的站内 HLS 播放地址（与 movie_api 的 playback_url 同一形状）。"""
    return f"{HLS_URL_PREFIX}/{quote(fan_code, safe='')}/playlist.m3u8"


class CloudMovieService:
    """网盘根目录的一级目录列表 / 搜索 / 孤儿播放地址。

    支持按序选择 token 池里的账号：`list_page` 用 `token_index`（1 起始）指定
    「第几个账号」，省略 / 1 就是默认 token。只作用于列表与搜索，详情与播放地址
    仍由默认 token 的播放链路负责（播放侧自己走 token 池探测）。
    """

    def __init__(self, yun_service, yun_path_prefix: str,
                 tokens: Sequence[str] | None = None):
        self.yun = yun_service
        self.root = (yun_path_prefix or "/").rstrip("/") or "/"
        raw = tokens if tokens is not None else [getattr(yun_service, "access_token", None)]
        self._tokens = [t for t in dict.fromkeys(str(x).strip() for x in raw if x) if t]
        # 索引 0 用默认视图；其余各自换凭证（视图共享同一个 httpx 客户端）
        self._views = [yun_service] + [yun_service.for_token(t) for t in self._tokens[1:]]

    @property
    def has_token(self) -> bool:
        return bool(self._tokens)

    @property
    def token_count(self) -> int:
        return len(self._tokens)

    def token_catalog(self) -> dict[str, Any]:
        """给前端的可选项：只暴露位置标签，不暴露真实 token。"""
        return {
            "default_index": 1 if self._tokens else 0,
            "tokens": [
                {"index": i, "label": token_label(i)}
                for i in range(1, len(self._tokens) + 1)
            ],
        }

    def token_view(self, token_index: int):
        """第 token_index（1 起始）个账号的 YunService 视图；越界抛 ValueError。"""
        if token_index < 1 or token_index > len(self._views):
            raise ValueError(f"token 序号不存在（当前共 {len(self._views)} 个账号）")
        return self._views[token_index - 1]

    async def list_page(self, *, page: int = 1, size: int = DEFAULT_SIZE,
                        sort: str = "time", order: str | None = None,
                        q: str = "", token_index: int = 1) -> dict[str, Any]:
        page = max(1, int(page))
        size = min(MAX_SIZE, max(1, int(size)))
        sort = normalize_sort(sort)
        order = normalize_order(order, sort)
        q = (q or "").strip()
        yun = self.token_view(token_index)

        if q:
            matched = self._sort(
                self._filter_dirs(await self._search_raw(q, yun), q=q), sort, order)
            data = matched[(page - 1) * size:page * size]
            has_more = page * size < len(matched)
        else:
            raw = await yun.get_file_list(
                self.root,
                start=(page - 1) * size,
                limit=size,
                order=sort,
                desc=1 if order == "desc" else 0,
            )
            data = []
            seen: set[str] = set()
            for item in raw:
                entry = self._dir_entry(item)
                if entry is None or entry["fan_code"] in seen:
                    continue
                seen.add(entry["fan_code"])
                data.append(entry)
            has_more = len(raw) >= size

        return {
            "page": page,
            "size": size,
            "sort": sort,
            "order": order,
            "q": q,
            "has_more": has_more,
            "data": data,
        }

    async def detail(self, fan_code: str) -> dict[str, str]:
        """孤儿目录的兜底详情：只给番号与服务端拼好的播放地址。"""
        validate_fan_code(fan_code)
        return {"fan_code": fan_code, "playback_url": playback_url_for(fan_code)}

    # -- 内部 -------------------------------------------------------------

    async def _search_raw(self, key: str, yun) -> list[dict]:
        """百度 search 翻页（search_files 存在时用它，替身只实现 search_file 时退一层）。"""
        search_all = getattr(yun, "search_files", None)
        if callable(search_all):
            return await search_all(key, self.root,
                                    recursion=1,
                                    page_size=SEARCH_PAGE_SIZE,
                                    max_pages=SEARCH_MAX_PAGES)
        return await yun.search_file(key, self.root)

    def _filter_dirs(self, items: list[dict], *, q: str) -> list[dict]:
        """只留根下的直接子目录，且目录名包含查询词（大小写不敏感）。"""
        q_low = q.casefold()
        seen: set[str] = set()
        out: list[dict] = []
        for item in items:
            if item.get("isdir") != 1:
                continue
            name = item.get("server_filename") or ""
            if not name or name in seen:
                continue
            path = item.get("path") or ""
            if path:
                parent = path.rstrip("/").rsplit("/", 1)[0]
                if parent != self.root:
                    continue
            if q_low not in name.casefold():
                continue
            seen.add(name)
            out.append({"fan_code": name, "mtime": entry_mtime(item)})
        return out

    def _dir_entry(self, item: dict) -> dict | None:
        if item.get("isdir") != 1:
            return None
        name = item.get("server_filename") or ""
        if not name:
            return None
        return {"fan_code": name, "mtime": entry_mtime(item)}

    def _sort(self, items: list[dict], sort: str, order: str) -> list[dict]:
        reverse = order == "desc"
        if sort == "name":
            return sorted(items, key=lambda x: (x["fan_code"].casefold(), x["fan_code"]),
                          reverse=reverse)
        # time：没有 mtime 的条目两个方向都排在最后
        with_time = [x for x in items if x.get("mtime") is not None]
        without_time = [x for x in items if x.get("mtime") is None]
        with_time.sort(key=lambda x: (x["mtime"], x["fan_code"].casefold()),
                       reverse=reverse)
        return with_time + without_time
