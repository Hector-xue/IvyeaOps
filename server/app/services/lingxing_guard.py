"""跨进程的领星请求意图。限同一台机器、支持文件锁的本地数据盘。

先落意图再外呼。存活请求持有自己的锁，普通读者仍能看上一次的有效快照。
进程被杀、拒绝写盘失败等会留下无锁的意图，其他进程和重启后的读者都要拒绝。
只能在持久切换版本后解除这些意图。每次请求独立，成功不能清除别的请求。
"""
from __future__ import annotations

from contextlib import contextmanager
import errno
import os
from pathlib import Path
import uuid


def sync_dir(path: Path) -> None:
    if os.name == "nt":
        # Python 的文件描述符接口不能在 Windows 上打开并同步目录。
        return
    fd = os.open(str(path), os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def replace(path: Path, data: bytes) -> None:
    tmp = path.with_name(uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)
        sync_dir(path.parent)
    finally:
        tmp.unlink(missing_ok=True)


def _lock(file, *, wait: bool) -> None:
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(file.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(file, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))


@contextmanager
def publish(data_dir: Path):
    """只串行化凭据文件的检查及发布。不得持锁等待网络。"""
    with (data_dir / ".lingxing-publish.lock").open("a+b") as file:
        _lock(file, wait=True)
        yield


def _directory(epoch: Path) -> Path:
    return epoch.parent.parent / ".lingxing-requests"


@contextmanager
def request(epoch: Path):
    directory = _directory(epoch)
    directory.mkdir(parents=True, exist_ok=True)
    sync_dir(directory.parent)
    marker = directory / (epoch.name + "." + uuid.uuid4().hex + ".pending")
    lease = marker.with_suffix(".lock")
    try:
        with lease.open("x+b") as file:
            _lock(file, wait=False)
            with marker.open("xb") as intent:
                os.fsync(intent.fileno())
            sync_dir(directory)
            # 只在已获得明确结果或已持久撤权时调用。异常退出不能清除此标记。
            yield marker.unlink
    finally:
        lease.unlink(missing_ok=True)


def unresolved(epoch: Path, *, locked: bool = False) -> list[Path]:
    """仅 FileNotFound 表示没有意图，目录读取失败等必须向上传播。"""
    directory = _directory(epoch)
    try:
        files = os.listdir(directory)
    except FileNotFoundError:
        return []
    matches = [n for n in files if n.startswith(epoch.name + ".") and n.endswith(".pending")]
    if matches and not locked:
        # 两个读者不能把对方检查孤儿文件的临时锁误认成仍存活的请求。
        with publish(directory.parent):
            return unresolved(epoch, locked=True)
    found = []
    for name in matches:
        marker = directory / name
        try:
            with marker.with_suffix(".lock").open("r+b") as lease:
                try:
                    _lock(lease, wait=False)
                except OSError as exc:
                    if exc.errno == errno.EAGAIN or (os.name == "nt" and exc.errno == errno.EACCES):
                        continue
                    raise
        except FileNotFoundError:
            pass  # 已退出且释放锁，仍要核对请求意图是否存在。
        try:
            marker.stat()
        except FileNotFoundError:
            continue
        found.append(marker)
    return found
