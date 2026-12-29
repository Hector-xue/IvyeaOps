"""Monitor snapshots from synthetic mount tables plus one read-only OS sample."""
from types import SimpleNamespace

import pytest

from app.services import monitor_disks as disks, system_monitor


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(disks, "_seen", {})


def sample(*args):
    return SimpleNamespace(total=100, used=50, free=45, percent=52.6)


def test_linux_mounts(monkeypatch):
    table = r"""1 0 8:1 / / rw - ext4 /dev/vda1 rw
2 1 8:2 /db /alias rw - xfs /dev/vdb rw
3 1 8:2 / /data rw - xfs /dev/vdb rw
4 1 8:2 / /mirror rw - xfs /dev/vdb rw
5 1 0:1 / /dev/shm rw - tmpfs tmpfs rw
6 1 0:2 / /proc rw - proc proc rw
7 1 0:3 / /sys rw - sysfs sysfs rw
8 1 8:3 / /external\040drive ro - ext4 /dev/vdc ro
9 1 8:4 / /reserved rw - ext4 /dev/vdd rw"""
    fstab = r"""UUID=abc /data xfs defaults 0 1
/dev/vde /missing ext4 nofail 0 2
/data /bind none bind 0 0
/dev/vdg /optional ext4 noauto 0 0
tmpfs /ram tmpfs defaults 0 0"""
    entries = disks._linux_mounts(table, container=False)
    assert disks._expected(fstab) == {"/missing": "ext4", "/data": "xfs"}
    calls = []

    def usage(entry):
        calls.append(entry.mount)
        if entry.mount == "/reserved":
            raise PermissionError
        if entry.mount == "/external drive":
            return SimpleNamespace(total=100, used=91, free=8, percent=91.9)
        return sample()

    monkeypatch.setattr(disks, "_usage", usage)
    rows = disks._collect(entries, disks._expected(fstab), "/", False)
    assert [d.mount for d in rows] == ["/", "/data", "/external drive", "/reserved", "/missing"]
    assert calls == ["/", "/data", "/external drive", "/reserved"]
    assert rows[1].fstype == "xfs" and rows[1].percent == 52.6 and rows[1].free == 45
    assert rows[2].read_only and rows[2].status == "low_space"
    assert rows[3].status == "inaccessible" and rows[3].percent is None
    assert rows[4].status == "unmounted" and rows[4].total is None


def test_container_overlay_and_visible_bind_only(monkeypatch):
    table = """1 0 0:45 / / rw - overlay overlay rw
2 1 8:2 /db /warehouse rw - ext4 /dev/vdb rw
3 1 8:2 /db /duplicate rw - ext4 /dev/vdb rw
4 1 0:25 / /var/lib/another rw - overlay overlay rw
5 1 8:3 /etc/hosts /etc/hosts rw - ext4 /dev/vdc rw"""
    monkeypatch.setattr(disks, "_usage", sample)
    monkeypatch.setattr(disks, "_is_directory", lambda path: path != "/etc/hosts")
    rows = disks._collect(disks._linux_mounts(table, True), {}, "/", True)
    assert [(r.mount, r.fstype) for r in rows] == [("/", "overlay"), ("/warehouse", "ext4")]
    assert rows[0].total_hardware is None


def test_removed_remounted_failed_scan(monkeypatch):
    monkeypatch.setattr(disks, "_usage", sample)
    root, extra = disks.Mount("/", "ext4", "8:1"), disks.Mount("/x", "ext4", "8:2")
    disks._collect([root, extra], {}, "/", False)
    lost = disks._collect([root], {}, "/", False)
    assert lost[1].status == "unmounted" and lost[1].used is None
    failed = disks._collect([root], {}, "/", False, failed=True)
    assert failed[1].status == "failed"
    recovered = disks._collect([root, extra], {}, "/", False)
    assert recovered[1].status == "ok"
    moved = disks._collect([root, disks.Mount("/new", "ext4", "8:2")], {}, "/", False)
    assert [d.mount for d in moved] == ["/", "/new"]


def test_linux_unmount_race_never_reports_parent(monkeypatch):
    if not disks._LINUX:
        monkeypatch.setattr(disks, "_LINUX", True)
        monkeypatch.setattr(disks, "os", SimpleNamespace(
            O_PATH=1, O_DIRECTORY=2, O_NOFOLLOW=4, open=lambda path, flags: 7,
            fstat=lambda fd: SimpleNamespace(st_dev=0), major=lambda dev: 8, minor=lambda dev: 1,
            close=lambda fd: None,
        ))
    monkeypatch.setattr(disks.psutil, "disk_usage", lambda path: pytest.fail("read parent"))
    # Existing directory, but a different volume than the one in the mount table.
    row = disks._sample(disks.Mount("/", "ext4", "999999:1"), False)
    assert row.status == "unmounted" and row.total is None and row.free is None


@pytest.mark.parametrize("error,status", [
    (PermissionError(), "inaccessible"), (FileNotFoundError(), "unmounted"),
    (OSError(), "failed"), (ValueError(), "failed"),
])
def test_root_failure_is_local(monkeypatch, error, status):
    def fail(entry):
        raise error
    monkeypatch.setattr(disks, "_usage", fail)
    row = disks._sample(disks.Mount("/", "ext4"), False)
    assert row.status == status and row.percent is None


def test_native_windows_drive_and_macos_volumes(monkeypatch):
    def part(mount, fs, opts):
        return SimpleNamespace(mountpoint=mount, fstype=fs, opts=opts, device=mount)
    monkeypatch.setattr(disks.psutil, "disk_partitions", lambda all: [
        part("C:\\", "NTFS", "rw,fixed"), part("D:\\", "exFAT", "rw,removable"),
        part("E:\\", "", "cdrom"), part("Z:\\", "NTFS", "rw,remote"),
    ])
    monkeypatch.setattr(disks, "_windows_volumes", lambda: {"C:\\": "vol1", "D:\\": "vol1"})
    entries = disks._native_mounts(windows=True)
    assert [(e.mount, e.fstype) for e in entries] == [("C:\\", "NTFS"), ("D:\\", "exFAT")]
    monkeypatch.setattr(disks, "_usage", sample)
    assert [d.mount for d in disks._collect(entries, {}, "C:\\", False)] == ["C:\\"]
    monkeypatch.setattr(disks.psutil, "disk_partitions", lambda all: [
        part("/", "apfs", "ro"), part("/System/Volumes/Data", "apfs", "rw"),
        part("/System/Volumes/Preboot", "apfs", "ro"),
        part("/Volumes/Backup", "exfat", "rw"), part("/dev", "devfs", "rw"),
    ])
    entries = disks._native_mounts(windows=False)
    assert [e.mount for e in entries] == ["/", "/System/Volumes/Data", "/Volumes/Backup"]


def test_discovery_failure_preserves_snapshot(monkeypatch):
    def fail(*args, **kwargs):
        raise OSError
    monkeypatch.setattr(disks, "_discover", fail)
    monkeypatch.setattr(disks, "_usage", sample)
    snap = system_monitor.snapshot()
    assert snap.disk_scan_failed and snap.disk.total == 100 and snap.cpu.count >= 0


def test_live_monitor_snapshot():
    from app.routers.monitor import snapshot
    snap = snapshot(_user="synthetic")
    assert snap.disk == snap.disks[0]
    assert snap.disk_scope in ("container", "local")
    assert len({d.mount for d in snap.disks}) == len(snap.disks)
    assert snap.disk.total and snap.disk.percent is not None
    print("visible volumes", snap.disk_scope, snap.disk_scan_failed,
          [(d.mount, d.fstype, d.status, d.total, d.used, d.free, d.percent) for d in snap.disks])
