"""账号库：账号清单（index.json）+ 每个账号一个目录放登录文件副本。

目录结构（都在 ops 数据目录下，目录 0700、文件 0600）::

    cli_accounts/
      index.json                    账号清单、最近一次切换
      <provider>/<账号编号>/        这个账号的登录副本（同时是命令行能直接用的配置目录）
      <provider>/_backup/           切换前当前生效的那份，核对不上时拿它回滚
      <provider>/_login/<编号>/     网页登录进行中的临时目录

登录文件一律整份原子搬运（写临时文件 → fsync → 改名），搬之前只校验是不是完整的 JSON，
防止把命令行写到一半的文件搬过去。
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .model import Account

logger = logging.getLogger("ivyea.services.cli_accounts")

_lock = threading.RLock()


def root() -> Path:
    from app.core.config import settings
    return _private_dir(Path(settings.data_dir) / "cli_accounts")


def _private_dir(d: Path) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:                       # Windows 上没有这套权限位，靠用户目录本身的 ACL
        pass
    return d


def provider_dir(provider: str) -> Path:
    return _private_dir(root() / provider)


def slot(provider: str, account_id: str) -> Path:
    return _private_dir(provider_dir(provider) / account_id)


def backup_slot(provider: str) -> Path:
    return _private_dir(provider_dir(provider) / "_backup")


def login_dir(provider: str, token: str) -> Path:
    return _private_dir(_private_dir(provider_dir(provider) / "_login") / token)


def new_id() -> str:
    return secrets.token_hex(4)


# ── 文件搬运 ────────────────────────────────────────────────────────────────

def read_json(path: Path) -> Optional[Any]:
    """读一个 JSON 文件；不存在 / 不完整回 None。"""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return None


def write_private(path: Path, data: bytes) -> None:
    """原子写一个只有本用户能读的文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(3)}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def write_json(path: Path, obj: Any) -> None:
    write_private(path, json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8"))


def copy_json(src: Path, dst: Path) -> None:
    """整份搬一个 JSON 文件。源文件不在或不是完整的 JSON 就报错，不搬。"""
    raw = src.read_bytes()
    try:
        json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f"{src.name} 不是完整的 JSON（可能正被写入）") from exc
    write_private(dst, raw)


def remove_tree(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


# ── 清单 ─────────────────────────────────────────────────────────────────────

def _index_path() -> Path:
    return root() / "index.json"


def _load() -> Dict[str, Any]:
    data = read_json(_index_path())
    if not isinstance(data, dict):
        data = {}
    data.setdefault("accounts", [])
    data.setdefault("last_switch", {})
    return data


def _save(data: Dict[str, Any]) -> None:
    write_json(_index_path(), data)


def accounts(provider: Optional[str] = None) -> List[Account]:
    with _lock:
        out = [Account.from_dict(a) for a in _load()["accounts"] if isinstance(a, dict)]
    return [a for a in out if provider is None or a.provider == provider]


def get(provider: str, account_id: str) -> Optional[Account]:
    return next((a for a in accounts(provider) if a.id == account_id), None)


def by_uid(provider: str, uid: str) -> Optional[Account]:
    return next((a for a in accounts(provider) if a.uid and a.uid == uid), None)


def upsert(acct: Account) -> Account:
    with _lock:
        data = _load()
        rows = [a for a in data["accounts"] if not (a.get("provider") == acct.provider and a.get("id") == acct.id)]
        if not acct.added_at:
            acct.added_at = time.time()
        rows.append(acct.to_dict())
        rows.sort(key=lambda a: (a.get("provider", ""), a.get("added_at", 0)))
        data["accounts"] = rows
        _save(data)
    return acct


def update(provider: str, account_id: str, **fields: Any) -> Optional[Account]:
    with _lock:
        acct = get(provider, account_id)
        if acct is None:
            return None
        for k, v in fields.items():
            setattr(acct, k, v)
        return upsert(acct)


def delete(provider: str, account_id: str) -> None:
    with _lock:
        data = _load()
        data["accounts"] = [a for a in data["accounts"]
                            if not (a.get("provider") == provider and a.get("id") == account_id)]
        _save(data)
    remove_tree(provider_dir(provider) / account_id)


def last_switch(provider: str) -> Dict[str, Any]:
    with _lock:
        return dict(_load()["last_switch"].get(provider) or {})


def record_switch(provider: str, entry: Dict[str, Any]) -> None:
    with _lock:
        data = _load()
        data["last_switch"][provider] = entry
        _save(data)
