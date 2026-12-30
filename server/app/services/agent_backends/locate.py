"""找各家 Agent 的可执行文件、读版本号。全仓库只此一份。

以前这件事有三份：``runners._find_bin``（审计）、``agents/overview.find``（外部智能体页）、
各 driver 自己的 ``_claude_bin`` / ``_codex_bin``…… 三份的搜索路径不一样，于是出现过
「概览说装了、审计说没装」。现在都来问这里。

搜索顺序（每家一样）：
  1. 系统配置里显式填的路径（``<id>_bin``，也认 ``IVYEA_OPS_<ID>_BIN`` 环境变量）
  2. PATH
  3. systemd 的 PATH 很瘦，再补几处常见安装目录（hermes 自带 node、~/.local/bin、/usr/local/bin）
     Windows 上可执行文件带 .exe/.cmd/.bat 后缀，且 X_OK 不可靠，所以不看执行位。
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Optional

from app.core.proc import no_window_kwargs

from .catalog import AGENTS

logger = logging.getLogger("ivyea.services.agent_backends.locate")



def extra_dirs() -> list[str]:
    """systemd 的 PATH 里没有、但 Agent 常装在那儿的目录。"""
    from app.core import integrations

    dirs = [
        *integrations.extra_path_dirs(),
        str(Path.home() / ".hermes" / "node" / "bin"),
        str(Path.home() / ".local" / "bin"),
        str(Path.home() / ".npm-global" / "bin"),
        "/usr/local/bin",
        "/usr/bin",
    ]
    # ivyea 随 ops 一起装在同一个 venv 里（打包版、源码版都是），这个目录排最前
    dirs.insert(0, str(Path(sys.executable).resolve().parent))
    seen: set[str] = set()
    out: list[str] = []
    for d in dirs:
        if d and d not in seen:
            seen.add(d)
            out.append(d)
    return out


def _configured(setting_key: str) -> str:
    if not setting_key:
        return ""
    try:
        from app.core import hub_settings
        value = str(hub_settings.get(setting_key) or "").strip()
    except Exception:  # noqa: BLE001
        logger.debug("读 %s 失败（旁路）", setting_key, exc_info=True)
        return ""
    return value if value and Path(value).is_file() else ""


def find(agent_id: str) -> Optional[str]:
    """可执行文件的绝对路径；没装返回 None。"""
    info = AGENTS.get(agent_id)
    if info is None:
        return None
    path = find_executable(info.executable, info.path_setting)
    if path or info.id != "dsh":
        return path
    # Desktop CLI 可单独注册，Windows 的用户 npm 目录不一定在服务的 PATH 中。
    if sys.platform == "win32":
        npm = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "npm"
        return next((str(npm / n) for n in ("dsh.cmd", "dsh.exe") if (npm / n).is_file()), None)
    if sys.platform == "darwin":
        return shutil.which("dsh", path="/opt/homebrew/bin")
    return None


def find_executable(exe: str, setting_key: str = "") -> Optional[str]:
    """按同一套搜索顺序找任意命令行（不在智能体目录里的也行，比如额度监控要找的 grok）。"""
    configured = _configured(setting_key)
    if configured:
        return configured
    hit = shutil.which(exe)
    if hit:
        return hit
    win = sys.platform == "win32"
    names = [exe, exe + ".exe", exe + ".cmd", exe + ".bat"] if win else [exe]
    for root in extra_dirs():
        for name in names:
            cand = Path(root) / name
            if cand.is_file() and (win or os.access(cand, os.X_OK)):
                return str(cand)
    return None


def path_env(binary: str, base: Optional[dict] = None) -> str:
    """子进程的 PATH：可执行文件自己的目录 + 常见目录 + 原 PATH。
    claude/codex 是 node 脚本，要能找到同目录下的 node。"""
    current = (base or os.environ).get("PATH", "")
    parts = [str(Path(binary).parent), *extra_dirs(), *current.split(os.pathsep)]
    seen: set[str] = set()
    out = []
    for p in parts:
        if p and p not in seen:
            seen.add(p)
            out.append(p)
    return os.pathsep.join(out)


_VERSIONS: dict[str, tuple[float, str]] = {}
_VERSION_LOCK = threading.Lock()


def version(binary: str, *, wait: float = 1.5) -> str:
    """``--version`` 里的第一个版本号。

    最多等 ``wait`` 秒：Hermes 的 --version 会顺手联网查更新，要十几秒，不能拖着整页。
    没等到的在后台接着取，下次就有了。按文件改动时间缓存，升级后自然失效。
    """
    t = threading.Thread(target=_read_version, args=(binary,), daemon=True, name="agent-version")
    t.start()
    t.join(wait)
    with _VERSION_LOCK:
        return (_VERSIONS.get(binary) or (0.0, ""))[1]


def _read_version(binary: str) -> str:
    try:
        stamp = os.stat(os.path.realpath(binary)).st_mtime
    except OSError:
        stamp = 0.0
    with _VERSION_LOCK:
        hit = _VERSIONS.get(binary)
    if hit and hit[0] == stamp:
        return hit[1]
    try:
        env = {**os.environ, "PATH": path_env(binary)}
        out = subprocess.run([binary, "--version"], capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=40, stdin=subprocess.DEVNULL, env=env,
                             **no_window_kwargs())
        m = re.search(r"\d+\.\d+(?:\.\d+)?", (out.stdout or "") + (out.stderr or ""))
        ver = m.group(0) if m else ""
    except (OSError, subprocess.SubprocessError):
        logger.debug("读 %s 版本失败（旁路）", binary, exc_info=True)
        return ""
    with _VERSION_LOCK:
        _VERSIONS[binary] = (stamp, ver)
    return ver
