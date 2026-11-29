"""M3U8 重写工具

只保留代理真正用到的两项能力：
- 移除 `#EXT-X-KEY`（加密密钥）标签（默认行为）
- 把覆盖 token 注入每条 URI（播放链接上用另一个网盘凭证时）

URI 不做路径前缀改写：分片 / 变体 / #EXT-X-MAP 等相对地址保持相对，
HLS 播放器会相对 m3u8 自身的 URL 解析，因此无论应用挂在根路径还是
nginx 子路径（如 /movies）下，分片都能正确命中代理。
"""
import re
from typing import Optional
from urllib.parse import quote

# 属性列表里的 URI（#EXT-X-MAP / #EXT-X-MEDIA / #EXT-X-I-FRAME-STREAM-INF …）
_URI_ATTRIBUTE = re.compile(r'(URI=")([^"]*)(")')


def _inject_token(uri: str, access_token: str) -> str:
    """给相对 URI 追加 access_token；绝对 URI 原样返回。"""
    if not uri or uri.startswith(("http://", "https://", "//")):
        return uri
    separator = "&" if "?" in uri else "?"
    return f"{uri}{separator}access_token={quote(access_token, safe='')}"


def rewrite_m3u8(
    content: bytes,
    keep_key: bool = False,
    access_token: Optional[str] = None,
) -> bytes:
    """重写 m3u8 内容。

    Args:
        content: 原始 m3u8 字节
        keep_key: 是否保留 #EXT-X-KEY（默认剥离）
        access_token: 覆盖 token；给定时注入每条 URI。None/空串 = 不注入，
            输出与改造前完全一致。

    解析失败时原样返回。
    """
    try:
        text = content.decode('utf-8')
    except (UnicodeDecodeError, AttributeError):
        return content

    lines = []
    for line in text.split('\n'):
        stripped = line.strip()
        if stripped and not keep_key and stripped.startswith('#EXT-X-KEY:'):
            continue  # 默认去掉加密密钥标签
        if access_token and stripped:
            # 保留行尾空白（CRLF 的 \r 不能丢）
            body = line.rstrip()
            tail = line[len(body):]
            if stripped.startswith('#'):
                body = _URI_ATTRIBUTE.sub(
                    lambda m: m.group(1) + _inject_token(m.group(2), access_token) + m.group(3),
                    body,
                )
            else:
                body = _inject_token(body, access_token)
            line = body + tail
        lines.append(line)

    return '\n'.join(lines).encode('utf-8')
