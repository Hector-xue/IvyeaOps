"""PyInstaller-friendly IvyeaOps backend launcher."""
from __future__ import annotations

import os
import logging
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

logger = logging.getLogger("ivyeaops_server")


def _force_utf8_stdio() -> None:
    """把 stdout/stderr 钉成 UTF-8。**必须在任何分支之前跑。**

    IvyeaOps 起内置 agent 时走 `<exe> agent-serve …`，子进程的 stdout 是
    NUL / 日志文件 / 管道 —— 不是控制台。Windows 上 Python 这时按系统代码页
    编码（中文机器 = GBK），而 agent 的开场白里有 ✓、正文全是中文：一个字符
    编不出来就是 UnicodeEncodeError，serve 当场退出，用户只看到
    "All connection attempts failed"。（实测崩过，v1.15.16 之前。）
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except Exception:
            logger.debug("stream.reconfigure 失败（旁路，已忽略）", exc_info=True)


_force_utf8_stdio()

# Run the bundled IvyeaAgent's serve straight from this exe — checked BEFORE the
# heavy IvyeaOps imports so the frozen package needs no separate Python/pip/agent
# install. IvyeaOps starts this via `<exe> agent-serve --host … --port …`.
if len(sys.argv) > 1 and sys.argv[1] == "agent-serve":
    from ivyea_agent.cli import main as _agent_main  # bundled via PyInstaller --collect-all
    raise SystemExit(_agent_main(["serve", *sys.argv[2:]]))

# Standalone IvyeaAgent CLI straight from this exe: `<exe> ivyea <args>` == `ivyea <args>`.
# Lets a Windows `ivyea` launcher run the *in-exe* agent (always in sync with IvyeaOps,
# no separate Python/pip install needed). Checked BEFORE the heavy IvyeaOps imports.
if len(sys.argv) > 1 and sys.argv[1] == "ivyea":
    # This exe is a *windowed* (GUI-subsystem) PyInstaller build → it has no console, so
    # sys.stdin/stdout/stderr are None. Attach to the launching terminal's console and
    # reopen the std streams, otherwise the agent TUI can't read/write and any
    # `sys.stdin.isatty()` used to crash with AttributeError.
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.kernel32.AttachConsole(-1)  # ATTACH_PARENT_PROCESS
        except Exception:
            logger.debug("ctypes.windll.kernel32.AttachConsole 失败（旁路，已忽略）", exc_info=True)
        for _name, _dev, _mode in (("stdin", "CONIN$", "r"), ("stdout", "CONOUT$", "w"),
                                    ("stderr", "CONOUT$", "w")):
            if getattr(sys, _name, None) is None:
                try:
                    setattr(sys, _name, open(_dev, _mode, encoding="utf-8", errors="replace",
                                             buffering=1))
                except Exception:
                    logger.debug("setattr 失败（旁路，已忽略）", exc_info=True)
    from ivyea_agent.cli import main as _agent_main
    raise SystemExit(_agent_main(sys.argv[2:]))

import uvicorn


from app.core.version import runtime_root as _runtime_root


# 桌面包在构建时备好独立浏览器。正常使用仍优先取已更新的系统 Edge 或 Chrome。
if sys.platform == "win32" and getattr(sys, "frozen", False):
    from app.core import windows_update as _updates
    _exit = _updates.dispatch(_runtime_root(), sys.argv[1:])
    if _exit is not None:
        raise SystemExit(_exit)

if getattr(sys, "frozen", False):
    _web_root = _runtime_root() / ("_internal" if sys.platform == "win32" else ".") / "warehouse-browser"
    if _web_root.is_dir():
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(_web_root))

if sys.argv[1:] == ["check-warehouse-browser"]:
    # 发布前只打开包内浏览器的空白页，验证底层驱动、浏览器和站点适配器均已装入。
    from playwright.sync_api import sync_playwright
    from ivyea_agent.desk.member import browser as _member_browser
    with sync_playwright() as _driver:
        _browser = _driver.chromium.launch(headless=True, executable_path=_driver.chromium.executable_path,
                                            chromium_sandbox=True)
        try:
            if _browser.new_page().url != "about:blank" or not callable(_member_browser.lookup):
                raise SystemExit(1)
        finally:
            _browser.close()
    raise SystemExit(0)


def _create_desktop_shortcut(root: Path) -> None:
    if not sys.platform.startswith("win") or not getattr(sys, "frozen", False):
        return
    exe = root / "IvyeaOpsServer.exe"
    if not exe.is_file():
        exe = _runtime_root() / "IvyeaOpsServer.exe"
    ps = r"""
$ErrorActionPreference = 'SilentlyContinue'
$Target = $env:IVYEA_SHORTCUT_TARGET
$WorkDir = $env:IVYEA_SHORTCUT_WORKDIR
$Candidates = @()
try { $Candidates += [Environment]::GetFolderPath('Desktop') } catch {}
try { $Candidates += (New-Object -ComObject WScript.Shell).SpecialFolders.Item('Desktop') } catch {}
if ($env:OneDrive) { $Candidates += (Join-Path $env:OneDrive 'Desktop') }
if ($env:PUBLIC) { $Candidates += (Join-Path $env:PUBLIC 'Desktop') }
$Candidates = $Candidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -Unique
foreach ($Desktop in $Candidates) {
  try {
    $Shell = New-Object -ComObject WScript.Shell
    $Shortcut = $Shell.CreateShortcut((Join-Path $Desktop 'IvyeaOps.lnk'))
    $Shortcut.TargetPath = $Target
    $Shortcut.WorkingDirectory = $WorkDir
    $Shortcut.Description = '启动 IvyeaOps 工作台'
    $Shortcut.IconLocation = $Target
    $Shortcut.Save()
    break
  } catch {}
}
"""
    env = {**os.environ, "IVYEA_SHORTCUT_TARGET": str(exe), "IVYEA_SHORTCUT_WORKDIR": str(root)}
    try:
        kwargs = {}
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
            env=env,
            cwd=str(root),
            timeout=15,
            **kwargs,
        )
    except Exception:
        logger.debug("kwargs = {} 失败（旁路，已忽略）", exc_info=True)


def _already_running(url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/api/health", timeout=1) as resp:
            return resp.status == 200
    except Exception:
        return False


def _control_window_enabled() -> bool:
    return (
        getattr(sys, "frozen", False)
        and sys.platform in ("win32", "darwin")
        and os.getenv("IVYEA_OPS_CONTROL_WINDOW", "1").lower() not in {"0", "false", "no"}
    )


def _ensure_ivyea_launcher() -> None:
    """Windows：放一个能用的 `ivyea` 启动器（`<exe> ivyea %*` → 内置 IvyeaAgent CLI），让 PowerShell
    里输入 `ivyea` 就能打开内置 agent（随 IvyeaOps 更新，无需单独装 Python）。若 ~/.local/bin 下有
    失效的 pip 空壳 `ivyea.exe`（.exe 在 PATHEXT 里优先于 .cmd、且 import ivyea_agent 报错），实测
    它坏了就改名成 .disabled 让 ivyea.cmd 生效。幂等；出错不影响启动。"""
    if not sys.platform.startswith("win") or not getattr(sys, "frozen", False):
        return
    try:
        exe = Path(sys.executable).resolve()
        home = Path(os.environ.get("USERPROFILE") or Path.home())
        localbin = home / ".local" / "bin"
        localbin.mkdir(parents=True, exist_ok=True)
        # start "" /wait /b：GUI-subsystem exe 从 shell 直接跑不会阻塞，用 /b 在同一控制台跑、
        # /wait 等它退出，配合 exe 内的 AttachConsole 让交互 TUI 占住当前 PowerShell 终端。
        content = f'@echo off\r\nstart "" /wait /b "{exe}" ivyea %*\r\n'
        cmd = localbin / "ivyea.cmd"
        try:
            if not cmd.exists() or cmd.read_text(encoding="utf-8", errors="replace") != content:
                cmd.write_text(content, encoding="utf-8")
        except OSError:
            logger.debug("cmd.write_text 失败（旁路，已忽略）", exc_info=True)
        broken = localbin / "ivyea.exe"
        if broken.exists():
            is_broken = True
            try:  # CREATE_NO_WINDOW=0x08000000，别弹黑框
                r = subprocess.run([str(broken), "--version"], capture_output=True,
                                   timeout=20, creationflags=0x08000000)
                is_broken = r.returncode != 0
            except Exception:
                is_broken = True
            if is_broken:
                try:
                    disabled = localbin / "ivyea.exe.disabled"
                    if disabled.exists():
                        disabled.unlink()
                    broken.rename(disabled)
                except OSError:
                    logger.debug("disabled = localbin / ivyea.exe.disabled 失败（旁路，已忽略）", exc_info=True)
    except Exception:
        logger.debug("Path 失败（旁路，已忽略）", exc_info=True)


def _bootstrap_frozen_env():
    if not getattr(sys, "frozen", False):
        return
    from app.core import writer
    supplied = os.environ.pop("IVYEA_OPS_ADMIN_PASSWORD", None)
    fallback = os.environ.pop("ADMIN_PASSWORD", None)
    from dotenv import dotenv_values
    root = _runtime_root()
    if root != Path(sys.executable).resolve().parent:
        old_path = Path(sys.executable).resolve().parent / "data"
        if old_path.exists() and any(old_path.iterdir()):
            raise RuntimeError("发现旧版数据目录，请先核对并隔离升级")
        os.environ.setdefault("IVYEA_OPS_ROOT", str(root))
    if sys.platform == "win32":
        root = _updates.owner(root)
    configured = os.environ.get("IVYEA_OPS_ROOT", "").strip()
    if configured:
        root = Path(configured).expanduser().resolve()
    stored = dotenv_values(root / "server" / ".env")
    writer.reserve(Path(os.getenv("IVYEA_OPS_DATA_DIR") or stored.get("IVYEA_OPS_DATA_DIR") or root / "data"))
    logs_dir = root / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None:
        sys.stdout = (logs_dir / "ivyeaops.out.log").open("a", encoding="utf-8", buffering=1)
    if sys.stderr is None:
        sys.stderr = (logs_dir / "ivyeaops.err.log").open("a", encoding="utf-8", buffering=1)
    # 上面刚把 None 的流换成了日志文件对象，得对新流再钉一次（模块顶上那次
    # 作用在旧流上）。控制台也一样：附了控制台时它默认走系统代码页。
    _force_utf8_stdio()

    env_file = root / "server" / ".env"
    if not env_file.exists():
        from app.core.desktop_bootstrap import initialize
        initialize(env_file, supplied or fallback)
    return root


_desktop_root = _bootstrap_frozen_env()

from app.core.config import settings
from app.core.version import app_version
from ivyeaops_asgi import app

if _desktop_root is not None and (sys.argv[1:] != ["--ivyea-trial"] or not (_desktop_root / "IvyeaOpsServer.exe").exists()):
    _create_desktop_shortcut(_desktop_root)
_ensure_ivyea_launcher()


def _open_browser_when_ready(server) -> None:
    browser_host = "127.0.0.1" if settings.host in {"0.0.0.0", "::"} else settings.host
    url = f"http://{browser_host}:{settings.port}"
    health_url = f"{url}/api/health"
    for _ in range(40):
        try:
            with urllib.request.urlopen(health_url, timeout=1) as resp:
                if server.started and not server.should_exit and resp.status == 200:
                    webbrowser.open(url)
                    return
        except Exception:
            time.sleep(0.5)
    logger.warning("服务未就绪，请核对端口和日志")


def _run_with_control_window(server, listener) -> None:
    try:
        from launcher.window import Window
    except ImportError:
        logger.exception("无法加载桌面窗口")
        server.run(sockets=[listener])
        return

    host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(settings.host, settings.host)
    address = f"[{host}]" if ":" in host and not host.startswith("[") else host
    url = f"http://{address}:{listener.getsockname()[1]}"
    server_thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, name="ivyeaops-server", daemon=True)
    window = Window(server, server_thread, url, app_version(), _runtime_root() / "client" / "public" / "favicon.ico")
    server_thread.start()
    try:
        window.run(lambda: _already_running(url), os.getenv("IVYEA_OPS_SERVER_OPEN_BROWSER", "1") != "0")
    finally:
        if server_thread.is_alive() and not server.should_exit:
            server.should_exit = True
            server_thread.join(timeout=8)


if __name__ == "__main__":
    config = uvicorn.Config(app, host=settings.host, port=settings.port)
    with config.bind_socket() as listener:
        server = uvicorn.Server(config)
        if sys.platform == "win32" and getattr(sys, "frozen", False):
            _updates.STARTUP = server
        if _control_window_enabled():
            _run_with_control_window(server, listener)
        else:
            if getattr(sys, "frozen", False) and os.getenv("IVYEA_OPS_SERVER_OPEN_BROWSER", "1") != "0":
                threading.Thread(target=_open_browser_when_ready, args=(server,), daemon=True).start()
            server.run(sockets=[listener])
        if not server.started:
            raise SystemExit(3)
