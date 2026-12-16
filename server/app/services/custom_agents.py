"""系统配置 → 智能体 →「命令行智能体」：常见几家的预设（本机装没装自动探测）+ 已启用的 + 自己填的（ADR-0081）。

只管配置的读写和校验；跑起来是 ``agent_backends.custom_cli`` 的事，注册进智能体列表是 registry 的事。
装了的不自动启用（老用户什么都不动时，名册和全局智能体都和以前一样），页面上一键接入。
"""
from __future__ import annotations

from typing import Any

from app.core import hub_settings
from app.core.errors import ServiceError
from app.services.agent_backends import custom_cli, registry


def overview() -> dict[str, Any]:
    raw = hub_settings.get("custom_agents") or []
    items = raw if isinstance(raw, list) else []
    enabled = {(d.get("preset") or d.get("key")): bool(d.get("enabled", True)) for d in items if isinstance(d, dict)}
    presets = []
    for p in custom_cli.which_installed():
        presets.append({**p, "id": custom_cli.ID_PREFIX + p["key"], "enabled": enabled.get(p["key"], False)})
    custom = [{**d, "id": custom_cli.ID_PREFIX + str(d.get("key"))} for d in items
              if isinstance(d, dict) and not d.get("preset")]
    return {"presets": presets, "custom": custom}


def save(items: list[dict[str, Any]]) -> dict[str, Any]:
    clean: list[dict[str, Any]] = []
    seen: set[str] = set()
    for d in items[:40]:
        if d.get("preset"):
            if d["preset"] not in custom_cli.PRESETS:
                raise ServiceError(status_code=400, detail=f"没有这个预设：{d['preset']}")
            key = d["preset"]
            row = {"preset": key, "enabled": bool(d.get("enabled", True))}
        else:
            spec = custom_cli.spec_from_dict(d)
            if spec is None:
                raise ServiceError(status_code=400, detail="自己填的命令要有：名字（小写字母数字）、可执行文件、参数里带 {prompt}")
            if spec.key in custom_cli.PRESETS:
                raise ServiceError(status_code=400, detail=f"「{spec.key}」和预设重名了，换个名字")
            key = spec.key
            row = {"key": spec.key, "label": spec.label, "bin": spec.bin, "args": list(spec.args),
                   "write_args": list(spec.write_args), "check": spec.check, "enabled": bool(d.get("enabled", True))}
        if key in seen:
            continue
        seen.add(key)
        clean.append(row)
    hub_settings.save({"custom_agents": clean})
    registry.invalidate()
    return overview()
