"""在本机找命令行工具（五家智能体 + kiro-cli）。

2026-12-09 解耦复查以前，这里还管审计的「选谁跑 / 拼命令行 / 解析输出 / 子进程环境」，和各家
适配器（agent_backends）里的同一套重复着。那些现在只在适配器里有一份，审计走
``services.audit_runner`` → ``registry.get(id).run_task``。这里只剩「按名字找可执行文件」：
五家智能体统一问 ``agent_backends.locate``，其余（kiro-cli）沿用老规则。
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Optional


def _extra_paths() -> list[str]:
    """PATH dirs that hold agent CLIs beyond systemd's minimal default.

    Sources, in order:
      1. hub_settings (hermes_node_bin, bun_bin)
      2. ~/.hermes/node/bin and ~/.local/bin (works for non-root installs)
      3. The standard /usr/local/bin and /usr/bin.
    """
    from app.core import integrations
    return [
        *integrations.extra_path_dirs(),
        str(Path.home() / ".hermes" / "node" / "bin"),
        str(Path.home() / ".local" / "bin"),
        "/usr/local/bin",
        "/usr/bin",
    ]


def _find_bin(name: str) -> Optional[str]:
    """执行器的可执行文件。五家 Agent 统一问 agent_backends.locate（全仓库一份搜索规则）。"""
    from app.services.agent_backends import catalog, locate
    agent_id = catalog.agent_of(name)
    if agent_id in catalog.AGENTS:
        return locate.find(agent_id)
    # 其余（kiro-cli）沿用老规则：显式路径 → PATH → 常见目录
    from app.core import integrations
    direct_lookup = {"kiro-cli": integrations.kiro_cli_bin}.get(name)
    if direct_lookup:
        configured = direct_lookup()
        if configured:
            return configured
    p = shutil.which(name)
    if p:
        return p
    win = sys.platform == "win32"
    candidates = [name, name + ".exe", name + ".cmd", name + ".bat"] if win else [name]
    for root in _extra_paths():
        for n in candidates:
            cand = Path(root) / n
            if cand.is_file() and (win or os.access(cand, os.X_OK)):
                return str(cand)
    return None
