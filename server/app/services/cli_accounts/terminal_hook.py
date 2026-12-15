"""终端会话的「撞上限接着做」钩子：脚本放哪、登记成什么命令、请求往哪写（ADR-0074）。

单独一个底层模块：service（装 / 卸钩子）和 resume（处理钩子的请求）都用它，互不依赖。
"""
from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path

from . import vault

#: 钩子脚本的文件名，也是在那一家设置里认出「ops 装的那条」的标记
HOOK_FILE = "limit_hook.py"


def hits_dir() -> Path:
    d = vault.root() / "_hits"
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def hook_script() -> Path:
    """把钩子脚本放进账号库（升级 ops 后内容可能变：每次都按包里的版本重写）。"""
    src = Path(__file__).with_name("hook_script.py")
    dst = vault.root() / "hooks" / HOOK_FILE
    dst.parent.mkdir(parents=True, exist_ok=True)
    data = src.read_bytes()
    if not dst.exists() or dst.read_bytes() != data:
        vault.write_private(dst, data)
    return dst


def hook_command(provider: str) -> str:
    parts = [sys.executable, str(hook_script()), str(hits_dir()), provider]
    if sys.platform == "win32":
        return " ".join(f'"{p}"' for p in parts)
    return " ".join(shlex.quote(p) for p in parts)
