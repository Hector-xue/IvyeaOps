"""任务来源适配器登记表。"""
from __future__ import annotations

from typing import Optional

from .base import Adapter
from .feishu_bitable import BitableAdapter
from .github import GitHubAdapter
from .operations import OperationsAdapter

ADAPTERS: dict[str, Adapter] = {a.kind: a for a in (OperationsAdapter(), BitableAdapter(), GitHubAdapter())}


def get(kind: str) -> Optional[Adapter]:
    return ADAPTERS.get(kind)


def catalog() -> list[dict]:
    return [{"kind": a.kind, "label": a.label,
             "fields": [{"key": f.key, "label": f.label, "default": f.default, "required": f.required, "hint": f.hint}
                        for f in a.fields]} for a in ADAPTERS.values()]
