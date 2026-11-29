"""token 作用域 —— 缓存键的第一段

内容缓存与 fsid 缓存都按 (作用域, 网盘路径) 定位。默认 token 的作用域是空串，
此时键与改造前**逐字节相同**，现有磁盘 / Redis 缓存继续命中；覆盖 token 用
token 的指纹做前缀，因此两个凭证看到的是两份互不可见的缓存。

键的拼法只在这里定义一次，别在调用点手工拼接 —— 漏一处就是跨账号串号。
"""
from typing import Optional


def scoped_key(scope: Optional[str], path: str) -> str:
    """把作用域前缀拼到缓存键上；空作用域原样返回 path。"""
    if not scope:
        return path
    return f"{scope}:{path}"
