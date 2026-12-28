"""Local filesystem discovery for the monitor. Never probe a missing mount's parent."""
from __future__ import annotations

import ntpath
import os
import posixpath
import re
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Optional

import psutil
from pydantic import BaseModel

_LINUX = sys.platform.startswith("linux")
_WINDOWS = sys.platform.startswith("win")
# Do not stat network filesystems or trigger automounts on every refresh.
_SKIP = frozenset("""
    proc sysfs tmpfs devtmpfs devfs ramfs bpf debugfs devpts cgroup cgroup2 pstore
    tracefs mqueue hugetlbfs securityfs autofs squashfs iso9660 fusectl configfs
    nsfs rpc_pipefs binfmt_misc efivarfs overlay aufs nfs nfs4 smbfs cifs sshfs
    fuse.sshfs afpfs webdav 9p
""".split())
_lock = threading.Lock()
# Removable media not declared in fstab remain visible for five minutes after removal.
_seen: dict[str, tuple[Mount, float]] = {}


class DiskInfo(BaseModel):
    mount: str
    fstype: str = ""
    status: Literal["ok", "low_space", "unmounted", "inaccessible", "failed"]
    read_only: Optional[bool] = None
    total: Optional[int] = None
    used: Optional[int] = None
    free: Optional[int] = None
    percent: Optional[float] = None  # psutil/df: excludes reserved blocks
    total_hardware: Optional[int] = None
    percent_hardware: Optional[float] = None


@dataclass(frozen=True)
class Mount:
    mount: str
    fstype: str = ""
    identity: str = ""
    read_only: Optional[bool] = None
    source: str = ""  # internal only, never expose device names or credentials


def _decode(value: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), value)


def _local(source: str, fstype: str) -> bool:
    return fstype not in _SKIP and (source.startswith("/dev/") or fstype in {"zfs", "bcachefs"})


def _expected(fstab: str) -> dict[str, str]:
    paths = {}
    for line in fstab.splitlines():
        parts = line.partition("#")[0].split()
        if len(parts) < 4:
            continue
        source, path, fs, opts = parts[:4]
        if (path.startswith("/") and fs not in _SKIP and
                not {"noauto", "bind", "rbind", "x-systemd.automount"}.intersection(opts.split(",")) and
                (_local(source, fs) or source.startswith(("UUID=", "LABEL=", "PARTUUID=", "PARTLABEL=")))):
            paths[posixpath.normpath(_decode(path))] = fs
    return paths


def _is_directory(path: str) -> bool:
    return os.path.isdir(path)


def _linux_mounts(table: str, container: bool) -> list[Mount]:
    """Prefer filesystem roots over bind aliases, retaining visible Docker volumes."""
    roots, aliases = [], []
    for line in table.splitlines():
        left, _, right = line.partition(" - ")
        fields = left.split()
        fs, source = right.split()[:2]
        dev, root, path, opts = fields[2:6]
        path = _decode(path)
        if path != "/" and not _local(source, fs):
            continue
        item = Mount(path, fs, dev, "ro" in opts.split(","), source)
        if path == "/" or root == "/" or fs in {"btrfs", "zfs"}:
            roots.append(item)
        elif container and _is_directory(path):
            aliases.append(item)
    return roots + aliases


def _windows_volumes() -> dict[str, str]:
    # Python 3.12 can identify different drive letters mapped to the same volume.
    refs = {}
    if hasattr(os, "listvolumes"):
        try:
            for volume in os.listvolumes():
                for path in os.listmounts(volume):
                    refs[path.upper()] = volume
        except OSError:
            return refs  # psutil still has the mounted drives
    return refs


def _native_mounts(windows: bool) -> list[Mount]:
    entries = []
    refs = _windows_volumes() if windows else {}
    for part in psutil.disk_partitions(all=False):
        path, fs, opts = part.mountpoint, part.fstype, set(part.opts.split(","))
        if not path or fs.lower() in _SKIP or opts.intersection({"cdrom", "remote", "network"}):
            continue
        if windows:
            path = ntpath.normcase(path).upper()
        elif path.startswith("/System/Volumes/") and path != "/System/Volumes/Data":
            # macOS sealed system volumes include auxiliary APFS boot and recovery views.
            continue
        entries.append(Mount(path, fs, refs.get(path, part.device), "ro" in opts))
    return entries


def _discover(container: bool) -> list[Mount]:
    if _LINUX:
        entries = _linux_mounts(Path("/proc/self/mountinfo").read_text(errors="replace"), container)
        if not any(e.mount == "/" for e in entries):
            raise ValueError("mount table lacks root")
        return entries
    return _native_mounts(_WINDOWS)


def _usage(entry: Mount):
    if _LINUX and entry.identity:
        # Use the same open file description for identity and statvfs. A directory
        # left behind by a concurrent unmount must never report its parent disk.
        fd = os.open(entry.mount, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            dev = os.fstat(fd).st_dev
            if entry.identity != f"{os.major(dev)}:{os.minor(dev)}":
                raise FileNotFoundError
            return psutil.disk_usage(fd)
        finally:
            os.close(fd)
    if not _WINDOWS and entry.mount != "/" and not os.path.ismount(entry.mount):
        # os.path.ismount hides access errors, so explicitly surface those first.
        os.stat(entry.mount)
        raise FileNotFoundError
    usage = psutil.disk_usage(entry.mount)
    if not _WINDOWS and entry.mount != "/" and not os.path.ismount(entry.mount):
        raise FileNotFoundError
    return usage


def _hardware(entry: Mount, fallback: int) -> int:
    if _LINUX and entry.source.startswith("/dev/"):
        try:
            block = Path("/sys/dev/block", entry.identity).resolve(strict=True)
            if (block / "partition").is_file():
                block = block.parent
            size = int((block / "size").read_text().strip()) * 512
            if size >= fallback:
                return size
        except (OSError, ValueError):
            return fallback
    return fallback  # legacy field on non-block devices


def _sample(entry: Mount, container: bool) -> DiskInfo:
    fields = {"mount": entry.mount, "fstype": entry.fstype}
    try:
        d = _usage(entry)
        if d.total <= 0:
            raise ValueError("unknown capacity")
        hardware = None if container else _hardware(entry, d.total)
        return DiskInfo(
            **fields, read_only=entry.read_only, total=d.total, used=d.used,
            free=d.free, percent=d.percent, total_hardware=hardware,
            percent_hardware=round(100 * d.used / hardware, 1) if hardware else None,
            status="low_space" if d.free <= 0 or d.percent >= 90 else "ok",
        )
    except PermissionError:
        return DiskInfo(**fields, status="inaccessible")
    except (FileNotFoundError, NotADirectoryError):
        return DiskInfo(**fields, status="unmounted")
    except (OSError, ValueError, psutil.Error):
        return DiskInfo(**fields, status="failed")


def _collect(entries: list[Mount], expected: dict[str, str], root: str, container: bool,
             failed: bool = False) -> list[DiskInfo]:
    paths = {e.mount for e in entries}
    if root not in paths:
        entries.append(Mount(root))
        paths.add(root)
    current: dict[str, Mount] = {}
    identities = set()
    # The primary disk remains first for older consumers of snapshot.disk.
    for item in sorted(entries, key=lambda e: (e.mount != root, e.mount not in expected)):
        if item.mount in current or (item.identity and item.identity in identities):
            continue
        if item.fstype == "btrfs" and any(existing.source == item.source for existing in current.values()):
            # btrfs subvolumes can report distinct st_dev while sharing the same pool.
            continue
        current[item.mount] = item
        if item.identity:
            identities.add(item.identity)
    missing = {path: fs for path, fs in expected.items() if path not in paths}
    with _lock:
        now = time.monotonic()
        for path, (entry, ts) in list(_seen.items()):
            if now - ts > 300 or (entry.identity in identities and path not in paths):
                del _seen[path]
            elif path not in paths:
                missing.setdefault(path, entry.fstype)
        _seen.update({p: (item, now) for p, item in current.items()})
    rows = [_sample(e, container) for e in current.values()]
    rows.extend(DiskInfo(mount=path, fstype=fs, status="failed" if failed else "unmounted")
                for path, fs in sorted(missing.items()))
    return rows


def volumes() -> tuple[list[DiskInfo], str, bool]:
    root = (os.environ.get("SystemDrive") or "C:").upper().rstrip("\\") + "\\" if _WINDOWS else "/"
    container = bool(os.getenv("container")) or os.path.isfile("/.dockerenv") or os.path.isfile("/run/.containerenv")
    failed = False
    try:
        entries = _discover(container)
    except (OSError, ValueError, psutil.Error):
        entries, failed = [], True
    expected = {}
    if _LINUX and not container:
        try:
            expected = _expected(Path("/etc/fstab").read_text(errors="replace"))
        except FileNotFoundError:
            expected = {}
        except OSError:
            failed = True
    return _collect(entries, expected, root, container, failed), "container" if container else "local", failed
