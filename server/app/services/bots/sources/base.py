"""任务来源适配器的协议（ADR-0084）。加一种来源 = 写一个适配器 + 在 registry 里登记一行，别处不改。

适配器只管「从外面读新条目」和「把结果写回去」；去重、建工作单、署名、包外部内容都在 :mod:`sources`（上一层）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class SourceError(ValueError):
    """给人看的一句话（连不上、没权限、配置不对）。"""


@dataclass
class Item:
    ref: str                      # 来源里的唯一编号（issue 号 / 记录 id），去重靠它
    title: str
    body: str = ""
    author: str = ""
    author_id: str = ""
    url: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class Field:
    """配置表单的一项（前端照这个渲染，别在前端再抄一份）。"""
    key: str
    label: str
    default: str = ""
    required: bool = False
    hint: str = ""


class Adapter(Protocol):
    kind: str
    label: str
    fields: list[Field]

    def check(self, cfg: dict[str, Any]) -> dict[str, Any]:
        """校验 + 规整配置，不对抛 SourceError。纯函数。"""
        ...

    async def fetch(self, cfg: dict[str, Any], limit: int) -> list[Item]:
        """待处理的条目（新的在前）。"""
        ...

    async def started(self, cfg: dict[str, Any], item_ref: str, mission: dict[str, Any]) -> None:
        """建好工作单了：来源那边标成「处理中」（做不到就什么都不做）。"""
        ...

    async def writeback(self, cfg: dict[str, Any], item_ref: str, text: str, ok: bool) -> None:
        """做完了：结果写回去、标成「已完成」。"""
        ...
