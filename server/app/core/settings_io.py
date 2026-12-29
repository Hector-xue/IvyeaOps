"""Shared lock, strict JSON field handling and durable settings file replacement."""
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path


def _path() -> Path:
    from app.core.config import settings
    return settings.data_dir / "hub_settings.json"


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("配置包含重复字段，请核对原文件")
        result[key] = value
    return result


@contextmanager
def settings_lock():
    # Ordinary saves and first-start migration share a lock independent of audit
    # availability. The OS releases it on process exit, including a forced stop.
    with _path().with_name(".settings.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield


def _publish_json(p: Path, on_disk: dict) -> None:
    fd, name = tempfile.mkstemp(prefix=".settings-", suffix=".tmp", dir=p.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(on_disk, output, ensure_ascii=False, indent=2)
            output.flush()
            os.fsync(output.fileno())
        tmp.replace(p)
        if os.name != "nt":
            parent = os.open(p.parent, os.O_RDONLY)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)
    finally:
        tmp.unlink(missing_ok=True)
