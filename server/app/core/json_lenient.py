"""解析模型写的 JSON：先按标准解析，失败了只修两类最常见、能安全修的毛病，再解析一次。

1. **字符串里没转义的英文双引号**：模型写中文时常把引号用成 ASCII 的 ``"``（``增长点就在"厚"这个属性上``）。
   判断规则：字符串里遇到 ``"``，看它后面第一个非空白字符 —— 是 ``, : } ]``、换行或结尾，就是字符串结束；
   否则是正文里的引号，转义掉。
2. **对象 / 数组末尾多一个逗号**（``[1, 2,]``）：在字符串外面才删。

另外把字符串里的裸换行转成 ``\\n``（标准 JSON 不允许，模型偶尔会写）。

修不好就返回 None —— 调用方照旧按「没有结构化结果」处理，绝不猜。

2026-12-03 生产实跑：广告搜索词审计的 520 行结构化结果，就因为一句 ``"厚"`` 整块被丢弃，
xlsx / HTML / 交付物全部下载不了。
"""
from __future__ import annotations

import json
from typing import Any, Optional

_CLOSERS = ",:}]"


def _repair(s: str) -> str:
    out = []
    in_str = esc = False
    n = len(s)
    i = 0
    while i < n:
        ch = s[i]
        if in_str:
            if esc:
                esc = False
                out.append(ch)
            elif ch == "\\":
                esc = True
                out.append(ch)
            elif ch == '"':
                j = i + 1
                while j < n and s[j] in " \t\r":
                    j += 1
                nxt = s[j] if j < n else ""
                if nxt == "" or nxt == "\n" or nxt in _CLOSERS:
                    in_str = False
                    out.append(ch)
                else:
                    out.append('\\"')
            elif ch == "\n":
                out.append("\\n")
            else:
                out.append(ch)
        else:
            if ch == '"':
                in_str = True
                out.append(ch)
            elif ch == ",":
                j = i + 1
                while j < n and s[j] in " \t\r\n":
                    j += 1
                if j < n and s[j] in "}]":
                    pass                      # 末尾多余的逗号
                else:
                    out.append(ch)
            else:
                out.append(ch)
        i += 1
    return "".join(out)


def loads(text: str) -> Optional[Any]:
    """标准解析；失败则修一次再解析；还失败返回 None。"""
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError:
        pass
    try:
        return json.loads(_repair(text))
    except ValueError:
        return None
