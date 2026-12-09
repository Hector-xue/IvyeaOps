"""哪些路径算「系统目录」—— 文件管理接口（services/agent_files）和建项目位置校验
（agents/project_service）共用。

原来两处都只列了 Linux 目录：程序跑在 Windows 上时 `C:\\Windows`、`C:\\Program Files` 拦不住；
跑在 macOS 上时 `/etc` 解析出来是 `/private/etc`，也不在名单里。这里按平台补齐。

判定只做字符串运算（不碰磁盘），平台可以显式传入，所以在任何一台机器上都能把三个平台的规则测全。
匹配按路径分段：`/bin` 拦 `/bin`、`/bin/ls`，不误拦 `/binaries`。
"""
from __future__ import annotations

import os
import sys
from collections.abc import Iterable, Mapping
from pathlib import PurePosixPath, PureWindowsPath

# 文件管理接口在 Linux 上一直拦的目录（与原来逐字一致）。
LINUX_DIRS = (
    "/proc", "/sys", "/dev", "/boot",
    "/etc", "/usr", "/lib", "/lib64", "/sbin", "/bin",
    "/var/lib", "/var/log",
    "/run",
)

# macOS：/etc、/var 是指向 /private 的软链接，解析后的路径落在 /private 下；
# /System 与 /Library 是系统本身和全机共享的配置（用户自己的 ~/Library 在 /Users 下，不受影响）。
MACOS_DIRS = (
    "/System", "/Library",
    "/private/etc", "/private/var/db", "/private/var/log", "/private/var/run", "/private/var/root",
)

# Windows：系统目录取环境变量（装在别的盘也对），取不到用默认值。
_WINDOWS_ENV_DIRS = (
    ("SystemRoot", r"C:\Windows"),
    ("ProgramFiles", r"C:\Program Files"),
    ("ProgramFiles(x86)", r"C:\Program Files (x86)"),
    ("ProgramW6432", r"C:\Program Files"),
    ("ProgramData", r"C:\ProgramData"),
)
# 系统盘根下的几个系统文件夹
_WINDOWS_DRIVE_DIRS = ("$Recycle.Bin", "System Volume Information", "Recovery", "Boot")


def windows_dirs(env: Mapping[str, str] | None = None) -> tuple[str, ...]:
    env = os.environ if env is None else env
    out = [env.get(k) or default for k, default in _WINDOWS_ENV_DIRS]
    drive = (env.get("SystemDrive") or "C:").rstrip("\\/")
    out += [f"{drive}\\{d}" for d in _WINDOWS_DRIVE_DIRS]
    return tuple(dict.fromkeys(out))


def _under_posix(path: str, base: str, *, fold: bool) -> bool:
    p, b = str(PurePosixPath(path)), str(PurePosixPath(base))
    if fold:
        p, b = p.casefold(), b.casefold()
    return p == b or p.startswith(b.rstrip("/") + "/")


def _under_windows(path: str, base: str) -> bool:
    if path.startswith("\\\\?\\"):        # 扩展长度前缀 \\?\C:\...
        path = path[4:]
    p, b = str(PureWindowsPath(path)).casefold(), str(PureWindowsPath(base)).casefold()
    return p == b or p.startswith(b.rstrip("\\") + "\\")


def under(path: str, base: str, platform: str | None = None) -> bool:
    """path 是否就是 base 或在 base 之下（按平台的大小写与分隔符规则）。"""
    platform = platform or sys.platform
    if platform.startswith("win"):
        return _under_windows(path, base)
    return _under_posix(path, base, fold=(platform == "darwin"))


def system_dir_hit(path: str, *, platform: str | None = None, env: Mapping[str, str] | None = None,
                   posix_dirs: Iterable[str] = LINUX_DIRS,
                   allow: Iterable[str] = ()) -> str | None:
    """path 落在哪个系统目录里；不在任何系统目录里返回 None。

    - Linux 查 ``posix_dirs``（调用方可以换成自己那套更严的名单）；macOS 额外查 ``MACOS_DIRS``
      （大小写不敏感，APFS 默认如此）；Windows 查 ``windows_dirs()``。
    - ``allow``：即使落在系统目录里也放行的根（本程序自己的目录 —— 万一有人把它解压进了
      Program Files，文件管理接口也还能看自己的数据）。
    """
    platform = platform or sys.platform
    if any(a and under(path, a, platform) for a in allow):
        return None
    if platform.startswith("win"):
        candidates: Iterable[str] = windows_dirs(env)
    elif platform == "darwin":
        candidates = (*posix_dirs, *MACOS_DIRS)
    else:
        candidates = posix_dirs
    for d in candidates:
        if under(path, d, platform):
            return d
    return None
