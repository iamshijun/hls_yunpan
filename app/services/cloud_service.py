"""云盘维度的影片目录列表服务。

数据源是网盘根（YUN_PATH_PREFIX）下的一级目录，目录名即番号。不缓存整轮目录：

- 浏览走百度 list 接口的 `order` / `desc` / `start` / `limit` 服务端分页；
- 搜索走百度 search 接口，只保留根下的直接子目录，再按当前 `sort` / `order` 排序后分页。

`fan_code` 保留网盘原文（与 movie_admin / Android 的目录口径一致），不做 NFKC 归一。
"""
from __future__ import annotations

from typing import Any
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
    """网盘根目录的一级目录列表 / 搜索 / 孤儿播放地址。"""

    def __init__(self, yun_service, yun_path_prefix: str):
        self.yun = yun_service
        self.root = (yun_path_prefix or "/").rstrip("/") or "/"

    @property
    def has_token(self) -> bool:
        return bool(getattr(self.yun, "access_token", None))

    async def list_page(self, *, page: int = 1, size: int = DEFAULT_SIZE,
                        sort: str = "time", order: str | None = None,
                        q: str = "") -> dict[str, Any]:
        page = max(1, int(page))
        size = min(MAX_SIZE, max(1, int(size)))
        sort = normalize_sort(sort)
        order = normalize_order(order, sort)
        q = (q or "").strip()

        if q:
            matched = self._sort(self._filter_dirs(await self._search_raw(q), q=q), sort, order)
            data = matched[(page - 1) * size:page * size]
            has_more = page * size < len(matched)
        else:
            raw = await self.yun.get_file_list(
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

    async def _search_raw(self, key: str) -> list[dict]:
        """百度 search 翻页（search_files 存在时用它，替身只实现 search_file 时退一层）。"""
        search_all = getattr(self.yun, "search_files", None)
        if callable(search_all):
            return await search_all(key, self.root,
                                    recursion=1,
                                    page_size=SEARCH_PAGE_SIZE,
                                    max_pages=SEARCH_MAX_PAGES)
        return await self.yun.search_file(key, self.root)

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
