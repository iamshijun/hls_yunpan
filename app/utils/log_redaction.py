"""日志凭证脱敏 —— access_token 永远不落日志

`HTTPX_LOG=true` 是排障时开的开关，而排障时日志最可能被贴到聊天窗口或工单里。
所以脱敏装在 logger 上而不是靠调用方自觉：

- `httpx` / `httpcore` 的请求 URL 带 query
- `uvicorn.access` 原样打印请求行（含 `?access_token=…`），且自带 handler、
  不经过根 handler，所以必须单独挂

打码是**就地改 record**，不把参数折叠成字符串 —— uvicorn 的 AccessFormatter 会
解包 `record.args` 五元组，改成 None 会让整行访问日志丢失。
"""
import logging
import re
from typing import Iterable, Optional

MASK = "***"

# 参数形式固定：access_token=<值>，值的边界是 & 、空白、引号或尖括号
_TOKEN_PARAM = re.compile(r"(access_token=)[^&\s\"'<>]+")

# 默认要装过滤器的 logger
DEFAULT_LOGGERS = ("httpx", "httpcore", "uvicorn", "uvicorn.access", "uvicorn.error")


def redact_text(text: str) -> str:
    return _TOKEN_PARAM.sub(r"\1" + MASK, text)


def _redact(value):
    return redact_text(value) if isinstance(value, str) else value


class RedactTokenFilter(logging.Filter):
    """把记录里出现的 access_token 值打码（保留记录本身与参数结构）。"""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _redact(record.msg)

        args = record.args
        if isinstance(args, tuple):
            record.args = tuple(_redact(a) for a in args)
        elif isinstance(args, dict):
            record.args = {key: _redact(value) for key, value in args.items()}
        return True


REDACT_FILTER = RedactTokenFilter()


def _has_filter(logger_or_handler) -> bool:
    return any(isinstance(f, RedactTokenFilter) for f in logger_or_handler.filters)


def install(
    logger_names: Iterable[str] = DEFAULT_LOGGERS,
    root_handlers: Optional[Iterable[logging.Handler]] = None,
) -> None:
    """装脱敏过滤器。可重复调用（create_app 每次调用都会执行），不会叠加。"""
    for name in logger_names:
        logger = logging.getLogger(name)
        if not _has_filter(logger):
            logger.addFilter(REDACT_FILTER)

    handlers = root_handlers
    if handlers is None:
        handlers = logging.getLogger().handlers
    for handler in handlers:
        if not _has_filter(handler):
            handler.addFilter(REDACT_FILTER)
