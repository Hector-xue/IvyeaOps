"""通知授权库及 SQLite 临时文件不作为业务数据导入、导出或下载。"""
from __future__ import annotations

from pathlib import Path

from app.core.config import settings

NAME = ".companion.sqlite3"
_NAMES = {NAME + suffix for suffix in ("", "-wal", "-shm", "-journal")}


def reserved(name: str) -> bool:
    return name.casefold().rstrip(". ") in _NAMES


def private(path: str | Path) -> bool:
    file = Path(path)
    if reserved(file.name):
        return True
    try:
        if reserved(file.resolve().name):
            return True
        if file.is_file() and file.stat().st_nlink > 1:
            for name in _NAMES:
                target = settings.data_dir / name
                if target.is_file() and file.samefile(target):
                    return True
    except (OSError, ValueError, RuntimeError):
        # 无法核实真实路径时不把文件交给下载接口。
        return True
    return False
