"""覆盖 token 的准入与作用域

播放链接可以带 `?access_token=…` 用另一个网盘凭证取内容。这里把三条规则集中
定义一次，路由与服务都只调用它：

1. 空值 → 用默认 token（作用域为空串，缓存键与改造前相同）
2. 等于默认 token → 同样视为没指定（否则同一个人会拿到两份缓存）
3. 其余值必须在白名单内，否则拒绝 —— 否则本服务就成了任意网盘账号的开放代理

作用域是 token 的指纹，不是 token 本身：它会进缓存键、磁盘文件名与 Redis field。
"""
import hashlib
from dataclasses import dataclass
from typing import FrozenSet, Optional

# 默认 token 的作用域是空串：缓存键因此与改造前逐字节相同
DEFAULT_SCOPE = ""


def scope_for(token: str) -> str:
    """token 的作用域标识（12 位十六进制指纹，不可反推 token）。"""
    return hashlib.sha256(token.encode()).hexdigest()[:12]


@dataclass(frozen=True)
class TokenChoice:
    """一次请求实际使用哪个凭证、落在哪个缓存作用域。

    `pinned` 表示调用方**点名**了某个凭证（包括点名默认账号）—— 那就不该
    再替他探测其它账号。它不能从 scope 推出来：点名默认账号时 scope 是空的。
    """

    token: Optional[str] = None   # 覆盖 token；None 表示沿用服务端的默认 token
    scope: str = DEFAULT_SCOPE
    pinned: bool = False

    @property
    def is_override(self) -> bool:
        return bool(self.scope)


DEFAULT_CHOICE = TokenChoice()


class TokenRejected(Exception):
    """请求带来的 token 不在允许列表内 —— 应映射为 401。"""


class PlaybackAuthError(Exception):
    """凭证被上游判为鉴权失败 —— 覆盖 token 是用户问题（401），默认 token 是运维问题（5xx）。"""

    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail
        super().__init__(detail)


class TokenPolicy:
    """按「默认 token / 白名单 / 开放模式」判断一次请求该用哪个凭证。

    `allow_any=True` 时白名单不再生效：任何非空 token 都接受。这等于把服务变成
    任意网盘账号的代理，只适用于不对公网开放、且调用方可信的实例。

    `trusted` 是服务端自己配置的凭证（token 池）：它们不需要再出现在白名单里，
    因为探测胜出后会被注入到分片 URL 上，播放器随后就是带着它们回来的。
    """

    def __init__(
        self,
        default_token: Optional[str] = None,
        allowed: FrozenSet[str] = frozenset(),
        allow_any: bool = False,
        trusted: FrozenSet[str] = frozenset(),
    ):
        self.default_token = default_token
        self.allowed = frozenset(t for t in (set(allowed) | set(trusted)) if t)
        self.allow_any = allow_any

    def resolve(self, requested: Optional[str]) -> TokenChoice:
        """把请求参数解析成 TokenChoice。不在白名单时抛 TokenRejected。"""
        token = (requested or "").strip()
        if not token:
            return DEFAULT_CHOICE
        if token == self.default_token:
            # 点名了默认账号：不去探测别人的盘
            return TokenChoice(token=None, scope=DEFAULT_SCOPE, pinned=True)
        if self.allow_any or token in self.allowed:
            return TokenChoice(token=token, scope=scope_for(token), pinned=True)
        # 不回显 token 本身：它可能是用户误贴的别人的凭证
        raise TokenRejected("access_token 不在允许列表内")

    def auth_error(self, choice: TokenChoice) -> PlaybackAuthError:
        """上游鉴权失败时，按「谁的凭证」决定状态码与文案。"""
        if choice.is_override:
            return PlaybackAuthError(401, "请求传入的 access_token 无效或已过期")
        if not self.default_token:
            return PlaybackAuthError(502, "服务端未配置默认 access_token，请改用播放链接上的 access_token")
        return PlaybackAuthError(502, "服务端默认 access_token 无效或已过期")


def resolve_for_request(
    policy: TokenPolicy, local_mode: bool, requested: Optional[str]
) -> TokenChoice:
    """播放相关端点共用的解析入口。

    本地模式下内容来自磁盘、凭证不参与，于是参数被忽略且不校验 ——
    本地开发不该被凭证配置拦住。这条规则只有这一份。
    """
    if local_mode:
        return DEFAULT_CHOICE
    return policy.resolve(requested)
