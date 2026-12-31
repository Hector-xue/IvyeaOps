"""Windows x64 program slots. Never copy, replace or initialise an existing database."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import stat
import subprocess
import tempfile
import time
import urllib.request
from zipfile import ZipFile

from app.core.version import WINDOWS_SLOTS as SLOTS

EXE = "IvyeaOpsServer.exe"
ACTIVE = ".ivyea-active.json"
STATUS = ".ivyea-update.json"
TAG = re.compile(r"v([0-9]{1,9})\.([0-9]{1,9})\.([0-9]{1,9})")
MARKERS = {"docs/history-writer.txt": "ivyea-history-v2",
           "docs/data-generation.txt": "ivyea-generation-v3",
           "docs/windows-update.txt": "ivyea-desktop-slots-v1"}
STARTUP = None


def check(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def number(tag):
    m = TAG.fullmatch(tag)
    check(m, "不是稳定发行版本")
    return tuple(map(int, m.groups()))


def text(path):
    check(path.is_file() and path.stat().st_size < 256 and not link(path), "安装标记不可用")
    return path.read_text(encoding="utf-8-sig").strip()


def link(path):
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def owner(program):
    return program.parent.parent if program.parent.name == SLOTS else program


def private_file(path, values):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as fp:
        json.dump(values, fp)
        fp.flush()
        os.fsync(fp.fileno())
    os.replace(tmp, path)


def record(path):
    if not os.path.lexists(path):
        return {}
    check(path.is_file() and not link(path) and path.stat().st_size < 4096, "更新记录异常")
    result = json.loads(path.read_bytes())
    check(isinstance(result, dict), "更新记录异常")
    return result


def location(home, slot):
    if slot == "base":
        return home
    check(re.fullmatch(r"v\d+\.\d+\.\d+-[a-z0-9_]{8,32}", slot), "无效程序目录")
    path = home / SLOTS / slot
    check(path.resolve() == path and not link(path.parent) and not link(path), "程序目录指向异常")
    return path


def active(home):
    data = record(home / ACTIVE)
    return location(home, data["slot"]) if data else home


def program_files(path, expected):
    check(text(path / "VERSION") == expected, "程序版本不一致")
    for name, value in MARKERS.items():
        check(text(path / name) == value, "目标程序不支持现有数据或升级协议")
    for name in [EXE, "client/dist/index.html"]:
        item = path / name
        check(item.is_file() and item.stat().st_size and item.resolve() == item, "程序文件不完整")
    check((path / "_internal").is_dir(), "缺少运行库")


def identity(home):
    from app.core import writer
    data = home / "data"
    cfg = home / "server" / ".env"
    marker = data / ".ivyea-writer"
    check(home.resolve() == home and data.resolve() == data and cfg.resolve() == cfg
          and cfg.is_file() and cfg.stat().st_size and not link(data)
          and not os.path.lexists(home / ".ivyea-current"), "仅支持原目录的独立 Windows 工作台")
    writer._check(data)
    value = text(marker)
    # This checks the Windows SID, volume, directory ID and the independent anchor.
    check(value.startswith("fresh-v3 "), "请先迁移不兼容的旧数据")
    writer._validate(data, value)
    return hashlib.sha256(value.encode()).hexdigest()


def eligible(program, data):
    home = owner(program)
    check(data.absolute() == home / "data" and active(home) == program,
          "自定义或非当前安装需单独升级")
    check(not any(os.environ.get(k) for k in
                  ("IVYEA_OPS_CONTROL_DIR", "IVYEA_OPS_CUSTODY_DIR", "IVYEA_OPS_ROOT")),
          "自定义安装需单独升级")
    identity(home)
    program_files(program, text(program / "VERSION"))
    return home


def check_busy(home):
    from contextlib import closing
    import sqlite3
    import psutil

    for name, table, query in (
        ("jobs", "jobs", "SELECT 1 FROM jobs WHERE status IN ('running','queued') LIMIT 1"),
        ("lingxing_reports", "leases", "SELECT owner FROM leases WHERE until_ts > ?"),
        ("members", "dispatch", "SELECT 1 FROM dispatch WHERE status IN ('queued','running') LIMIT 1"),
    ):
        path = home / "data" / (name + ".sqlite3")
        if path.exists():
            check(path.resolve() == path, "任务记录路径异常")
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as conn:
                if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    continue
                if table == "leases":
                    # Match report_ledger.lease without modifying a stopped installation.
                    owners = conn.execute(query, (time.time(),))
                    busy = any(psutil.pid_exists(int(owner.split("/", 1)[0])) for (owner,) in owners)
                else:
                    busy = conn.execute(query).fetchone() is not None
                check(not busy, "有任务正在执行，请完成后再更新")
    for path in (home / "data" / "missions").glob("*/mission.json"):
        data = json.loads(path.read_bytes())
        check(data.get("status") not in ("planning", "running", "reporting")
              and not (data.get("manager") or {}).get("busy"), "有工作单正在执行，请稍后重试")


def extract(zf: ZipFile, directory: Path, tag: str):
    """One official, verified onedir bundle. Never unpack config, data, device names or links."""
    number(tag)
    seen = set()
    files = []
    total = 0
    for info in zf.infolist():
        name = info.filename.rstrip("/")
        parts = name.split("/")
        check(parts[0] == "IvyeaOps" and all(
            p and not p.endswith((" ", ".")) and not re.search(r'[\\:\x00-\x1f<>|"?*]', p)
            and not PureWindowsPath(p).is_reserved() for p in parts
        ), "安装包路径异常")
        check(name.casefold() not in seen, "安装包路径重复")
        seen.add(name.casefold())
        kind = stat.S_IFMT(info.external_attr >> 16)
        check(kind in (0, stat.S_IFREG, stat.S_IFDIR), "安装包包含链接")
        if info.is_dir():
            continue
        check(len(parts) > 1 and parts[1] in {
            EXE, "_internal", "client", "VERSION", "docs", "skills", "scripts",
            "amazon-image-workflow", "README.md", "停止 IvyeaOps.bat", "更新 IvyeaOps Windows x64.bat",
            "升级已有工作台.bat",
        }, "安装包包含非程序文件")
        relative = PurePosixPath(*parts[1:])
        total += info.file_size
        files.append((info, relative))
    check(0 < total < 4 * 1024**3 and shutil.disk_usage(directory).free > total + 128 * 1024**2,
          "程序盘空间不足或安装包异常")
    for info, rel in files:
        dest = directory / rel
        dest.parent.mkdir(exist_ok=True, parents=True)
        check(dest.resolve() == dest, "安装包路径异常")
        with zf.open(info) as source, dest.open("xb") as out:
            shutil.copyfileobj(source, out, 1024 * 1024)
    program_files(directory, tag)



def file_proof(folder):
    value = hashlib.sha256()
    for item in sorted(folder.rglob("*")):
        check(not link(item), "程序目录中含有链接")
        if item.is_dir():
            continue
        check(item.is_file() and item.stat().st_nlink == 1, "程序文件异常")
        value.update(item.relative_to(folder).as_posix().encode() + b"\0")
        with item.open("rb") as fp:
            for block in iter(lambda: fp.read(1024 * 1024), b""):
                value.update(block)
    return value.hexdigest()


def environment():
    # PyInstaller's parent bootloader must not determine where the next program loads its DLLs.
    from app.core.proc import child_env
    env = child_env()
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    env.pop("PLAYWRIGHT_BROWSERS_PATH", None)
    return env


def spawn(program, *args):
    env = environment()
    if "--ivyea-trial" in args:
        env["IVYEA_OPS_SERVER_OPEN_BROWSER"] = "0"
    return subprocess.Popen([str(program / EXE), *args], cwd=program, env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, close_fds=True,
                            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)


def result(home, tag, phase, error=""):
    private_file(home / STATUS, {"phase": phase, "target": tag, "error": error})


def healthy(proc, port, tag):
    import psutil
    deadline = time.monotonic() + 90
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while proc.poll() is None and time.monotonic() < deadline:
        try:
            with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=2) as reply:
                info = json.load(reply)
            if (info.get("status") == "ok" and info.get("version") == tag and
                    any(c.status == psutil.CONN_LISTEN and c.laddr.port == port
                        for c in psutil.Process(proc.pid).net_connections(kind="tcp"))):
                return True
        except (OSError, ValueError, psutil.Error):
            pass
        time.sleep(.6)
    return False


def switch(home, old, new, tag, port, binding, *, bootstrap=False):
    """Called after graceful exit. Commit a pointer only after checking the new listener."""
    from app.core import writer
    previous = text(old / "VERSION")
    child = None
    try:
        check(active(home) == old and identity(home) == binding, "原安装已变化")
        with writer.lease(home / "data"):
            check_busy(home)
            program_files(new, tag)
            check(number(tag) > number(previous), "拒绝降级或重复安装")
        child = spawn(new, "--ivyea-trial")
        check(healthy(child, port, tag), "新版启动失败")
        check(identity(home) == binding and child.poll() is None, "安装身份或进程发生变化")
        private_file(home / ACTIVE, {"slot": new.name, "previous": "base" if old == home else old.name,
                                     "identity": binding, "tag": tag})
    except Exception:
        if child is not None and child.poll() is None:
            child.terminate()  # Only the exact trial process created here.
            child.wait(timeout=20)
        check(active(home) == old and identity(home) == binding, "无法重新确认原安装，请核对现场")
        if not bootstrap:
            recovered = spawn(old)
            check(healthy(recovered, port, previous), "原版启动异常，请检查 logs")
        result(home, tag, "error", "更新未完成，已保留原版本和当前数据。")
        raise
    result(home, tag, "done")


def supervise(program, slot, pid, port, binding):
    import psutil
    home = owner(program)
    new = location(home, slot)
    tag = text(new / "VERSION")
    parent = psutil.Process(int(pid))
    check(parent.pid == os.getppid() and Path(parent.exe()).resolve() == program / EXE,
          "更新进程来源不符")
    check(active(home) == program and identity(home) == binding, "原安装已变化")
    program_files(new, tag)
    result(home, tag, "installing")
    (new / ".ready").touch(exist_ok=False)
    try:
        parent.wait(timeout=100)
    except psutil.TimeoutExpired:
        result(home, tag, "error", "原服务未退出，未切换版本。")
        return 1
    try:
        switch(home, program, new, tag, int(port), binding)
    except Exception:
        if record(home / STATUS).get("phase") == "installing":
            result(home, tag, "error", "更新中断，请保留安装目录并检查工作台状态。")
        return 1
    return 0


def launch(program, new, port):
    home = owner(program)
    check(STARTUP and not STARTUP.should_exit and active(home) == program, "请从工作台程序启动后重试")
    check_busy(home)
    binding = identity(home)
    worker = spawn(program, "--ivyea-supervise", new.name, str(os.getpid()), str(port), binding)
    for _ in range(100):
        if worker.poll() is not None:
            break
        if (new / ".ready").is_file():
            STARTUP.should_exit = True
            return
        time.sleep(.15)
    raise RuntimeError("更新助手启动失败，当前工作台仍在运行")


def dispatch(program, args):
    if args == ["--update-existing"]:
        return choose_installation(program)
    if args and args[0] == "--ivyea-supervise":
        return supervise(program, *args[1:])
    home = owner(program)
    chosen = active(home)
    if args == ["--ivyea-trial"]:
        state = record(home / STATUS)
        check(home != program and state.get("phase") == "installing"
              and state.get("target") == text(program / "VERSION") and identity(home),
              "未授权的试启动")
    elif chosen != program:
        current = record(home / ACTIVE)
        check(identity(home) == current.get("identity"), "启动数据与安装不符")
        program_files(chosen, current["tag"])
        spawn(chosen, *args)
        return 0
    elif home != program:
        current = record(home / ACTIVE)
        check(identity(home) == current.get("identity"), "数据绑定不符")
        program_files(chosen, current["tag"])
    return None


def bridge(source, home):
    """Import a verified, separately extracted bundle for a stopped, compatible desktop."""
    from dotenv import dotenv_values
    from app.core import writer
    check(home != source and home not in source.parents and source not in home.parents,
          "请把新版解压到原安装目录以外的空文件夹")
    old = active(home)
    previous = text(old / "VERSION")
    tag = text(source / "VERSION")
    bootstrap = previous in ("v1.14.2", "v1.14.3")
    check((bootstrap or previous in ("v1.14.4", "v1.14.5")) and number(tag) > number(previous),
          "请选择已停止的 v1.14.2 至 v1.14.5 原安装目录，且目标版本须更高")
    binding = identity(home)
    if old == home:
        check(not os.path.lexists(home / ACTIVE), "原程序绑定异常")
    else:
        selected = record(home / ACTIVE)
        check(not bootstrap and selected.get("identity") == binding and selected.get("tag") == previous,
              "原程序绑定不符")
    if not bootstrap:
        eligible(old, home / "data")
    check(record(home / STATUS).get("phase") != "installing"
          and not (home / "data/.check-member-grants").exists(), "请先完成原安装检查或正在进行的更新")
    program_files(source, tag)
    for name in ("docs/history-writer.txt", "docs/data-generation.txt"):
        check(text(home / name) == MARKERS[name], "旧包的数据协议不兼容")
    env = dotenv_values(home / "server" / ".env")
    check(not any(os.getenv(k) or env.get(k) for k in (
        "IVYEA_OPS_DATA_DIR", "IVYEA_OPS_ROOT", "IVYEA_OPS_CONTROL_DIR", "IVYEA_OPS_CUSTODY_DIR"
    )), "自定义数据路径需单独迁移")
    port = int(os.getenv("IVYEA_OPS_PORT") or env.get("IVYEA_OPS_PORT") or "8001")
    check(0 < port < 65536 and env.get("IVYEA_OPS_SECRET"), "请检查原安装配置")
    original = home / EXE
    parked = home / "IvyeaOpsServer.pre-update"
    if bootstrap:
        check(original.is_file() and not link(original) and not os.path.lexists(parked), "原启动程序异常")
    with writer.lease(home / "data"):
        check_busy(home)
        slots = home / SLOTS
        slots.mkdir(mode=0o700, exist_ok=True)
        check(slots.resolve() == slots and not link(slots), "程序目录异常")
        new = Path(tempfile.mkdtemp(prefix=tag + "-", dir=slots))
        for name in (EXE, "_internal", "client", "VERSION", "docs", "skills", "scripts",
                     "README.md", "amazon-image-workflow", "停止 IvyeaOps.bat", "更新 IvyeaOps Windows x64.bat"):
            item = source / name
            if item.exists():
                check(not link(item) and not any(link(p) for p in item.rglob("*")), "请重新解压完整发行包")
                if item.is_dir():
                    shutil.copytree(item, new / name)
                else:
                    shutil.copy2(item, new / name)
        program_files(new, tag)
        check(active(home) == old and identity(home) == binding, "原安装已变化")
        result(home, tag, "installing")
        if bootstrap:
            original.rename(parked)
    try:
        switch(home, old, new, tag, port, binding, bootstrap=bootstrap)
    except BaseException:
        if bootstrap and active(home) == home and not os.path.lexists(original):
            parked.rename(original)
        raise
    return new


def choose_installation(source):
    import tkinter as tk
    from tkinter import filedialog, messagebox
    tk.Tk().withdraw()
    if (owner(source) / "server/.env").exists():
        messagebox.showinfo("更新工作台", "请打开当前工作台，点击左下角的检查更新。")
        return 0
    folder = filedialog.askdirectory(title="选择已停止的原工作台目录（含 data 和 server）")
    if not folder:
        return 0
    try:
        bridge(source, Path(folder).resolve())
    except Exception as exc:
        messagebox.showerror("未完成更新", str(exc) if isinstance(exc, RuntimeError)
                             else "请确认旧程序完全退出、目录可写且磁盘空间足够。保留原目录和配置。")
        return 1
    messagebox.showinfo("工作台已更新", "请使用桌面上的 IvyeaOps 快捷方式。以后在左下角检查更新即可。")
    return 0
