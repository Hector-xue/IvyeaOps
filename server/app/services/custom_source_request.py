"""REST 数据源的「请求行」（``GET /asin/{asin}``）：纯函数，不依赖任何别的服务模块。

注册表（保存时校验格式）和 REST 客户端（发请求）都用它 —— 放在这里而不是 custom_source_rest 里，
是因为 REST 客户端要读注册表的能力名，两边互相 import 会成环（test_architecture 守着）。
"""
from __future__ import annotations

import re
from typing import List, Tuple

_LINE = re.compile(r"^\s*(GET|POST)\s+(\S+)\s*$", re.I)
_PARAM = re.compile(r"\{(\w+)\}")


class RequestLineError(ValueError):
    """请求行写得不对：消息原样给用户看。"""


def parse_line(tool: str) -> Tuple[str, str]:
    """「GET /v1/asin/{asin}」→ ("GET", "/v1/asin/{asin}")；格式不对抛 RequestLineError。"""
    m = _LINE.match(str(tool or ""))
    if not m:
        raise RequestLineError(f"REST 数据源的请求要写成「GET /路径」或「POST /路径」，现在是：{str(tool)[:80]!r}")
    return m.group(1).upper(), m.group(2)


def path_params(path: str) -> List[str]:
    """路径里的占位符名，按出现顺序。"""
    return _PARAM.findall(str(path or ""))
