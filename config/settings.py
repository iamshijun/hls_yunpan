from pydantic_settings import BaseSettings
from pydantic import Field, AliasChoices
from typing import List, Optional


def _split_tokens(raw: Optional[str]) -> List[str]:
    """逗号分隔 → 去重保序的列表（丢掉空项与两端空白）。"""
    if not raw:
        return []
    return [t for t in dict.fromkeys(p.strip() for p in raw.split(",")) if t]


class Settings(BaseSettings):
    """应用配置"""
    app_name: str = "Yunpan HLS Proxy"
    app_version: str = "1.0.0"
    debug: bool = True

    # 服务配置
    host: str = "0.0.0.0"
    port: int = 8000

    # 百度网盘配置
    access_token: Optional[str] = None
    # 有序 token 池（逗号分隔）：第一个是默认 token，顺序即探测顺序。
    # 与 ACCESS_TOKEN 同时设置时以本项为准。
    access_tokens: str = ""
    # 允许播放链接自带的覆盖 token（逗号分隔）。为空 = 只接受默认 token。
    allowed_access_tokens: str = ""
    # 开放模式：接受任意覆盖 token（白名单失效）。仅用于不对公网开放的实例。
    allow_any_access_token: bool = False

    # 缓存配置
    cache_dir: str = "./cache"
    cache_ttl: int = 3600  # 缓存过期时间(秒)
    cache_enabled: bool = True  # 是否启用磁盘缓存 (Vercel 等只读文件系统应设为 False)
    cache_segments: bool = False  # 是否缓存HLS分片文件 (默认: 不缓存)

    # Redis / Upstash (Vercel KV) 配置 - 用于跨实例存储 fsid
    # 兼容多种注入的环境变量名: 自定义 REDIS_URL / Vercel KV / Upstash Marketplace
    redis_url: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "REDIS_URL", "KV_REST_API_URL", "UPSTASH_REDIS_REST_URL"
        ),
    )
    redis_token: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "REDIS_TOKEN", "KV_REST_API_TOKEN", "UPSTASH_REDIS_REST_TOKEN"
        ),
    )

    # HLS配置 ('asitanokibou' 为百度云盘的应用名称 )
    yun_path_prefix: str = "/apps/asitanokibou/movies"  # 网盘存储根路径（HLS 文件所在目录）

    # httpx 请求日志控制（默认关闭，避免打印请求URL等敏感信息）
    httpx_log: bool = False

    # 本地模式配置
    local_path: str = "./local_hls"  # 本地HLS文件存储目录，如果存在则自动启用本地模式

    # 目录 API 代理配置（影片库首页拉取列表/详情的外部服务）
    # base 必须来自配置；客户端不能覆盖，避免变成开放代理。
    catalog_api_base: str = "http://127.0.0.1:8010"
    catalog_api_token: Optional[str] = None
    catalog_timeout: float = 10.0

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"

    @property
    def token_pool(self) -> List[str]:
        """有序 token 池：去重保序、丢弃空项；ACCESS_TOKENS 无效时回退到 ACCESS_TOKEN。"""
        tokens = _split_tokens(self.access_tokens)
        return tokens or _split_tokens(self.access_token)

    @property
    def allowed_token_set(self) -> frozenset:
        """ALLOWED_ACCESS_TOKENS 切分后的白名单（空项丢弃）。"""
        return frozenset(
            t.strip() for t in self.allowed_access_tokens.split(",") if t.strip()
        )

settings = Settings()
