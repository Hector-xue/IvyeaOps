"""把技能目录软链接进某家智能体的原生技能目录（它会话里直接能用），断开时只删自己建的。

纯文件操作，不认识 Skill 中心：要挂哪些由调用方（共享层）算好传进来。哪个目录由适配器决定。

- 只建我们自己的链接；同名的已有目录（用户自己的技能）、指向别处的同名链接一律不碰；
- 挂过哪些记在目标目录的 ``.ivyea-ops-mounted`` 里，断开时只删这些；
- Windows 没开开发者模式时建不了软链接：跳过并记下，技能照样能经共享层的 MCP 读到。
"""
from __future__ import annotations

import logging
from pathlib import Path

from .protocol import SkillMount

logger = logging.getLogger("ivyea.services.agent_backends.skill_mount")

MARK = ".ivyea-ops-mounted"


def mount(target: Path, skills: list[SkillMount]) -> dict:
    target.mkdir(parents=True, exist_ok=True)
    mounted: list[str] = []
    skipped: list[str] = []
    for skill in skills:
        src = Path(skill.source).resolve()
        link = target / skill.name
        if link.is_symlink():
            (mounted if link.resolve() == src else skipped).append(link.name)
            continue
        if link.exists():
            skipped.append(link.name)
            continue
        try:
            link.symlink_to(src, target_is_directory=True)
            mounted.append(link.name)
        except OSError as exc:
            logger.info("挂载技能 %s 失败（经 MCP 仍可用）：%s", skill.name, exc)
            skipped.append(link.name)
    (target / MARK).write_text("\n".join(mounted), encoding="utf-8")
    return {"mounted": mounted, "skipped": skipped}


def unmount(target: Path) -> list[str]:
    mark = target / MARK
    if not mark.is_file():
        return []
    removed: list[str] = []
    for raw in mark.read_text(encoding="utf-8").splitlines():
        name = raw.strip()
        link = target / name
        if name and link.is_symlink():
            link.unlink()
            removed.append(name)
    mark.unlink()
    return removed
