"""Application version helpers."""
from __future__ import annotations

import subprocess
import logging
import sys
from pathlib import Path

logger = logging.getLogger("ivyea.core.version")


WINDOWS_SLOTS = ".ivyea-programs"


def storage_root(program: Path) -> Path:
    """Only a frozen Windows program in a version slot shares the original settings and data."""
    if sys.platform == "win32" and getattr(sys, "frozen", False) and program.parent.name == WINDOWS_SLOTS:
        return program.parent.parent
    return program


def runtime_root() -> Path:
    if getattr(sys, "frozen", False):
        binary = Path(sys.executable).resolve().parent
        # The .app has its executable in MacOS but ships the UI, guides,
        # skills, embedded browser and VERSION together under Resources.
        if sys.platform == "darwin" and binary.name == "MacOS":
            resources = binary.parent / "Resources"
            if (resources / "client").is_dir():
                return resources
        return binary
    return Path(__file__).resolve().parents[3]


_CACHED: str | None = None


def _git_tag(root: Path) -> str:
    """Latest tag reachable from HEAD on a git checkout, or '' if unavailable."""
    if not (root / ".git").exists():
        return ""
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "describe", "--tags", "--abbrev=0"],
            capture_output=True, text=True, timeout=3,
        )
        return (out.stdout or "").strip()
    except Exception:
        return ""


def app_version() -> str:
    """Reported version.

    Git checkouts use the latest reachable tag. Frozen bundles and containers
    read the VERSION file verified by the release workflow.

    Git checkout: **不缓存**——每次读 git tag。开发机在本机 commit+tag 发版后，运行中的
    服务下次检测就能反映最新 tag，无需重启（否则 _CACHED 停在启动时的旧版本，明明是最新代码
    却一直误报"有更新"变红）。git describe 很轻(~10ms)。frozen/VERSION 路径仍缓存。"""
    root = runtime_root()
    if not getattr(sys, "frozen", False):
        tag = _git_tag(root)
        if tag:
            return tag
    global _CACHED
    if _CACHED is not None:
        return _CACHED
    try:
        value = (root / "VERSION").read_text(encoding="utf-8").strip()
        if value:
            _CACHED = value
            return value
    except Exception:
        logger.debug("value = 失败（旁路，已忽略）", exc_info=True)
    _CACHED = "dev"
    return _CACHED
