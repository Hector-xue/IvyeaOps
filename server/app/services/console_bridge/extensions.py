"""会话扩展：别的业务给**它自己的**外部会话补系统提示、收尾处理回答（ADR-0084，Bot 的「家」会话用）。

桥不认识这些业务：业务包启动时 :func:`register` 一份 :class:`Extension`；不认识这条会话的扩展返回空 / 原样。
一份扩展出错不影响这一轮（记日志、当它没说话）。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable

logger = logging.getLogger("ivyea.services.console_bridge.extensions")


@dataclass
class Extension:
    name: str
    #: (会话 id, 所有者) → 追加在系统提示后面的一段；不认识这条会话返回 ""
    system: Callable[[str, str], str]
    #: (会话 id, 所有者, 回答) → 落库用的正文（比如剥掉给机器读的段落）；不认识原样返回
    on_answer: Callable[[str, str, str], str] = lambda sid, who, text: text


_EXT: dict[str, Extension] = {}


def register(ext: Extension) -> None:
    _EXT[ext.name] = ext


def system_for(session_id: str, principal: str) -> str:
    out = []
    for ext in list(_EXT.values()):
        try:
            part = ext.system(session_id, principal) or ""
        except Exception:  # noqa: BLE001
            logger.warning("会话扩展 %s 给系统提示出错", ext.name, exc_info=True)
            part = ""
        if part:
            out.append(part)
    return "".join(out)


def answer_for(session_id: str, principal: str, text: str) -> str:
    for ext in list(_EXT.values()):
        try:
            text = ext.on_answer(session_id, principal, text)
        except Exception:  # noqa: BLE001
            logger.warning("会话扩展 %s 收尾出错", ext.name, exc_info=True)
    return text
