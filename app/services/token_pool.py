"""token 池 —— 有序、带冷却

池的**顺序就是探测顺序**：请求没带 `?access_token=` 时，按这个顺序逐个尝试，
第一个取到内容的账号胜出。第一个元素同时是**默认 token**（缓存作用域为空串）。

冷却解决的是「一个坏账号拖慢每次请求」：凭证失效是确定性的（errno ‑6，一次普通
往返就返回），超时/限流是不确定的（真会等，而且可能恢复）。两档分开。
"""
import logging
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence

from .baiduyun_service import YunAuthError
from .token_policy import DEFAULT_CHOICE, TokenChoice, scope_for

logger = logging.getLogger(__name__)

# 凭证失效：进程内基本不会自愈（配置是启动时读的，换 token 必须重启），
# 所以冷却给长一些，避免每个请求都去撞一次。
AUTH_COOLDOWN_SECONDS = 600.0
# 超时 / 5xx / 限流：可能恢复，冷却短，过一会儿要继续试。
TRANSIENT_COOLDOWN_SECONDS = 60.0


def align_default_token(yun_service, pool: "TokenPool"):
    """把 BaiduYunService 对齐到池的默认账号。

    池里第一个 token 就是默认账号；两个服务（/hls、/metadata）都要用同一个，
    所以对齐逻辑收在这里一份。
    """
    default_token = pool.default_token
    if default_token and getattr(yun_service, "access_token", default_token) != default_token:
        return yun_service.for_token(default_token)
    return yun_service


class TokenPool:
    """按顺序排列的 token 池，带「暂时别碰这个账号」的冷却。"""

    def __init__(
        self,
        tokens: Sequence[str] = (),
        auth_cooldown: float = AUTH_COOLDOWN_SECONDS,
        transient_cooldown: float = TRANSIENT_COOLDOWN_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ):
        # 去重保序、去掉空项与两端空白
        self._tokens: List[str] = [
            t for t in dict.fromkeys(str(x).strip() for x in tokens) if t
        ]
        self.default_token = self._tokens[0] if self._tokens else None
        self.auth_cooldown = auth_cooldown
        self.transient_cooldown = transient_cooldown
        self._clock = clock
        self._cool: Dict[str, float] = {}  # token -> 冷却到期时刻

    @property
    def tokens(self) -> List[str]:
        return list(self._tokens)

    def __len__(self) -> int:
        return len(self._tokens)

    def choices(self) -> List[TokenChoice]:
        """本轮的探测顺序（跳过冷却中的账号）。

        第一个 token 用默认作用域（空串），其余各自用指纹作用域 ——
        这样默认账号的缓存键与改造前保持一致。
        """
        now = self._clock()
        result: List[TokenChoice] = []
        for offset, token in enumerate(self._tokens):
            if self._is_cooling(token, now):
                continue
            if offset == 0:
                result.append(DEFAULT_CHOICE)
            else:
                result.append(TokenChoice(token=token, scope=scope_for(token)))
        return result

    def is_cooling(self, token: str) -> bool:
        return self._is_cooling(token, self._clock())

    def token_of(self, choice: TokenChoice) -> str:
        """choice 对应的实际 token（默认账号的 choice.token 是 None）。"""
        return choice.token or self.default_token or ""

    def index_of(self, choice: TokenChoice) -> int:
        """账号序号（从 1 开始），只用于日志；找不到返回 0。"""
        try:
            return self._tokens.index(self.token_of(choice)) + 1
        except ValueError:
            return 0

    def cool_auth_failure(self, token: str) -> None:
        """凭证被上游判失效 —— 冷却较长。"""
        self._start_cooldown(token, self.auth_cooldown, "凭证失效")

    def cool_transient_failure(self, token: str) -> None:
        """超时 / 限流 / 其他上游错误 —— 冷却较短，之后还会重试。"""
        self._start_cooldown(token, self.transient_cooldown, "上游异常")

    def _is_cooling(self, token: str, now: float) -> bool:
        expires_at = self._cool.get(token)
        if expires_at is None:
            return False
        if now < expires_at:
            return True
        del self._cool[token]
        return False

    def _start_cooldown(self, token: str, seconds: float, reason: str) -> None:
        now = self._clock()
        if self._is_cooling(token, now):
            return  # 已在冷却中：不刷日志、不延长
        self._cool[token] = now + seconds
        # 只报「哪个账号（序号）」不报 token 本身
        logger.warning(
            f"token 池第 {self._tokens.index(token) + 1} 个账号{reason}，"
            f"暂停探测 {int(seconds)} 秒"
        )


class ProbeOutcome:
    """一次池探测的结果：命中项 + 胜出账号 + 期间的上游错误。"""

    def __init__(self) -> None:
        self.result: Any = None
        self.choice: Optional[TokenChoice] = None
        self.errors: List[Exception] = []

    @property
    def found(self) -> bool:
        return self.choice is not None


class ProbeFailed(Exception):
    """探测期间所有账号都失败（上游错误）。

    调用方应映射为 **502**，且**不要把 cause 的文本回显给客户端** —— 它可能包含
    带 token 的 URL。cause 只用于日志（日志侧已脱敏）。
    """

    def __init__(self, cause: Exception):
        self.cause = cause
        super().__init__("探测期间有账号出错")


async def probe(
    pool: TokenPool, attempt: Callable[[TokenChoice], Awaitable[Any]]
) -> ProbeOutcome:
    """按池顺序调用 `attempt`，第一个返回非 None 的账号胜出。

    `attempt` 返回 None =「这个账号没有」；抛 YunAuthError = 凭证失效（长冷却）；
    抛其它异常 = 上游出错（短冷却）。全部没命中且有过上游错误时抛 ProbeFailed，
    让调用方把「上游故障」与「文件不存在」区分开。分类逻辑只在这里定义一次。
    """
    outcome = ProbeOutcome()
    for choice in pool.choices():
        try:
            result = await attempt(choice)
        except YunAuthError as e:
            logger.warning(f"探测账号凭证失效（errno={e.errno}），跳过")
            pool.cool_auth_failure(pool.token_of(choice))
            continue
        except Exception as e:
            logger.warning(f"探测账号失败（可重试）: {e}")
            pool.cool_transient_failure(pool.token_of(choice))
            outcome.errors.append(e)
            continue
        if result is not None:
            outcome.result = result
            outcome.choice = choice
            return outcome

    if outcome.errors:
        raise ProbeFailed(outcome.errors[-1])
    return outcome
