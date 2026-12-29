"""首次运行向导 + 应用内更新的业务层（路由在 routers/setup.py，只解析参数、包响应）。

安装流产出纯文本行，``data:`` 帧由路由加（2026-12-08 解耦整改，见 ADR-0062）。

First-run Setup Wizard endpoints.

GET  /api/setup/status              — check whether the wizard needs to run
GET  /api/setup/install-stream      — SSE stream: install optional local CLIs
POST /api/setup/complete            — mark setup as done (write setup_done flag)

Design notes
------------
- needs_setup is True only when setup_done is explicitly False AND no password
  has been set yet (covers fresh installs).  Users who already configured the
  server manually before this feature existed will have setup_done=False but
  a password set, so they won't be forced through the wizard.
- The install-stream endpoint runs the platform installer in a subprocess and
  streams stdout/stderr as SSE events so the frontend can show a live log.
- All endpoints require authentication so an unauthenticated visitor cannot
  trigger package installations.
"""
from __future__ import annotations

from app.core.errors import ServiceError
from app.core.proc import no_window_kwargs
import asyncio
import logging
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
import zipfile
from pathlib import Path
from typing import AsyncGenerator
from app.core import hub_settings as _hs
from app.core.version import app_version

logger = logging.getLogger("ivyea.services.setup_service")

# Mapping from the agent name the frontend sends to the npm package to install.
_INSTALLABLE: dict[str, str] = {
    "codex":  "@openai/codex",
    "claude": "@anthropic-ai/claude-code",
}
_COMPONENTS = {"ivyea-agent", "legacy", "hermes", "codex", "claude", "all"}
_LATEST_RELEASE_API = "https://api.github.com/repos/Hector-xue/IvyeaOps/releases/latest"


def _version_tuple(value: str) -> tuple[int, int, int] | None:
    text = (value or "").strip().lstrip("vV")
    parts = text.split(".")
    if len(parts) < 3:
        return None
    nums: list[int] = []
    for p in parts[:3]:
        digits = ""
        for ch in p:
            if ch.isdigit():
                digits += ch
            else:
                break
        if not digits:
            return None
        nums.append(int(digits))
    return nums[0], nums[1], nums[2]


# ---------------------------------------------------------------------------
# Agent install — SSE stream
# ---------------------------------------------------------------------------

def _npm_bin() -> str | None:
    """Locate npm, searching PATH augmentations that systemd strips."""
    w = shutil.which("npm")
    if w:
        return w
    home = Path.home()
    candidates = [
        home / ".hermes" / "node" / "bin" / "npm",
        Path("/usr/local/bin/npm"),
        Path("/usr/bin/npm"),
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    return None


def _powershell_bin() -> str | None:
    return shutil.which("powershell") or shutil.which("powershell.exe") or shutil.which("pwsh")


def _runtime_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent

    candidates = [
        Path.cwd(),
        Path(__file__).resolve().parents[3],
    ]
    for root in candidates:
        if (root / "scripts" / "install-components.ps1").is_file():
            return root
    return Path(__file__).resolve().parents[3]


def _ivyea_bin(root: Path | None = None) -> str | None:
    found = shutil.which("ivyea")
    if found:
        return found
    root = root or _runtime_root()
    candidates = [
        root / "server" / ".venv" / "bin" / "ivyea",
        root / "server" / ".venv" / "Scripts" / "ivyea.exe",
        Path(sys.executable).resolve().parent / "ivyea",
        Path(sys.executable).resolve().parent / "ivyea.exe",
        Path.home() / ".local" / "bin" / "ivyea",
    ]
    for c in candidates:
        if c.is_file() and (sys.platform == "win32" or os.access(c, os.X_OK)):
            return str(c)
    return None


def _ivyea_install_shell(root: Path) -> str:
    import re
    from app.services.ivyea_agent_service import latest_agent_version

    local = os.environ.get("IVYEA_AGENT_LOCAL", "").strip()
    if not local:
        for source in (root / "agent", root.parent / "ivyea-agent"):
            if (source / "pyproject.toml").is_file():
                local = str(source)
                break
    if local and not (Path(local).expanduser() / "pyproject.toml").is_file():
        raise ServiceError(400, "指定的 IvyeaAgent 安装源不完整。")
    # **带上 [feishu] extra**：飞书接收端（卡片按钮回调 + 飞书对话）要用官方 SDK。
    # 不带的话，用户配完飞书、卡片也收到了，一点按钮什么都不发生——而他没有
    # 任何线索，因为缺的东西根本不在他机器上。装了它，接收端就跟着 agent 的
    # serve 自动跑起来，用户一个按钮都不用点。
    if local and Path(local).expanduser().is_dir():
        target = "-e " + shlex.quote(str(Path(local).expanduser()) + "[feishu]")
    else:
        repo = os.environ.get("IVYEA_AGENT_REPO", "https://github.com/Hector-xue/ivyea-agent.git")
        ref = os.environ.get("IVYEA_AGENT_REF", "").strip()
        if not ref:
            ref = latest_agent_version()
            if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", ref):
                raise ServiceError(503, "无法确认 IvyeaAgent 正式版本，请检查网络或指定安装源。")
        target = shlex.quote(f"ivyea-agent[feishu] @ git+{repo}@{ref}")

    py = shlex.quote(sys.executable)
    # Invoke the CLI installed beside this Python, never an unrelated PATH entry.
    ivyea = shlex.quote(str(Path(sys.executable).parent / "ivyea"))
    return (
        f"{py} -m pip install {target} && {py} -m pip check && "
        'mkdir -p "$HOME/.ivyea/knowledge" "$HOME/.ivyea/models" && '
        f"({ivyea} self doctor || true) && "
        f"({ivyea} retrieval sync --json >/dev/null 2>&1 || true) && "
        f"({ivyea} self service-start --host 127.0.0.1 --port 8765 || true)"
    )


def _windows_update_supported(root: Path) -> bool:
    from app.core.config import settings
    return (
        not (settings.data_dir / ".ivyea-writer").exists()
        and not (root / "server" / ".env").exists()
        and sys.platform.startswith("win")
        and (root / "IvyeaOpsServer.exe").is_file()
        and (root / "scripts" / "windows-action-gui.ps1").is_file()
    )


# ── In-app update with real progress (Windows x64) ───────────────────────────
# Two-phase flow driven by an in-app modal instead of the external WinForms
# window: (1) the backend downloads the zip itself, exposing live progress;
# (2) "install" spawns the detached updater with the pre-downloaded zip — it
# stops this backend, copies files, restarts. The frontend then polls
# /api/health until the new version is up.

_UPDATE_LOCK = threading.Lock()
_UPDATE_STATE: dict = {"phase": "idle", "percent": 0, "downloaded": 0, "total": 0,
                       "error": "", "zip_path": "", "target": ""}
_UPDATE_ZIP_URL = ("https://github.com/Hector-xue/IvyeaOps/releases/latest/download/"
                   "IvyeaOps-Windows-x64.zip")


def _check_history_protocol(zf):
    names = [n for n in zf.namelist() if n.split("/")[-1] == "IvyeaOpsServer.exe"]
    if len(names) == 1:
        marker = names[0][:-len("IvyeaOpsServer.exe")] + "docs/history-writer.txt"
        if (zf.namelist().count(marker) == 1 and zf.getinfo(marker).file_size < 64
                and zf.read(marker).strip() == b"ivyea-history-v2"):
            return
    raise RuntimeError("更新包不支持当前历史写入协议，已中止，请保留现有版本与数据")


def _check_generation(zf):
    _check_history_protocol(zf)
    exe = next(n for n in zf.namelist() if n.split("/")[-1] == "IvyeaOpsServer.exe")
    marker = exe[:-len("IvyeaOpsServer.exe")] + "docs/data-generation.txt"
    if (zf.namelist().count(marker) != 1 or zf.getinfo(marker).file_size >= 64
            or zf.read(marker).strip() != b"ivyea-generation-v3"):
        raise RuntimeError("更新包无法核实数据代次协议，请保留原版本")


def _update_download_worker(url: str, dest: Path) -> None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "IvyeaOps-updater"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            _UPDATE_STATE.update(total=total)
            done = 0
            with open(dest, "wb") as fh:
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    _UPDATE_STATE.update(
                        downloaded=done,
                        percent=round(100 * done / total, 1) if total else 0)
        # Integrity gate — a truncated/corrupt download must NEVER reach robocopy,
        # or it installs a broken onefile exe whose python3xx.dll fails to load
        # ("找不到指定的模块"). Three checks, cheap → definitive:
        size = dest.stat().st_size
        if size < 1024 * 1024:  # sanity: a real bundle is ~90MB
            raise RuntimeError("下载文件异常偏小，可能不是有效安装包")
        if total and size != total:  # byte count must match Content-Length exactly
            raise RuntimeError(
                f"下载不完整（{size}/{total} 字节），请重试更新")
        # Full CRC scan of the archive — catches silent truncation/corruption that
        # a size match alone can miss, and confirms the exe entry is present.
        try:
            with zipfile.ZipFile(dest) as zf:
                bad = zf.testzip()
                if bad is not None:
                    raise RuntimeError(f"安装包损坏（{bad} 校验失败），请重试更新")
                if not any(n.endswith("IvyeaOpsServer.exe") for n in zf.namelist()):
                    raise RuntimeError("安装包内未找到 IvyeaOpsServer.exe，下载可能损坏")
                _check_generation(zf)
        except zipfile.BadZipFile:
            raise RuntimeError("下载的文件不是有效的 zip 安装包，请重试更新")
        _UPDATE_STATE.update(phase="downloaded", percent=100, zip_path=str(dest))
    except Exception as exc:  # noqa: BLE001
        _UPDATE_STATE.update(phase="error", error=f"下载失败：{exc}")
        try:
            dest.unlink(missing_ok=True)
        except OSError:
            logger.debug("dest.unlink 失败（旁路，已忽略）", exc_info=True)


# GBrain 的安装脚本已移除。知识库现在由 IvyeaAgent 自带，GBrain 只剩尚未迁完的
# 旧读路径。它必须 pin 在某个 commit（上游 v0.35+ 改了配置 schema、废掉
# `init --pglite`），装的时候还要先拉 bun —— 对新用户是纯负担且经常装不上。


async def _component_install_stream(component: str) -> AsyncGenerator[str, None]:
    if component not in _COMPONENTS:
        yield f"ERROR: unknown component '{component}'. Supported: {', '.join(sorted(_COMPONENTS))}"
        yield "__ERROR__"
        return

    root = _runtime_root()
    script = root / "scripts" / "install-components.ps1"
    ps = _powershell_bin()
    if sys.platform.startswith("win"):
        if not script.is_file():
            yield f"ERROR: Windows installer not found: {script}"
            yield "__ERROR__"
            return
        if not ps:
            yield "ERROR: PowerShell not found. Please start IvyeaOps from a normal Windows environment."
            yield "__ERROR__"
            return
        cmd = [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Component", component]
    elif component in {"all", "ivyea-agent"}:
        try:
            command = await asyncio.to_thread(_ivyea_install_shell, root)
        except ServiceError as exc:
            yield f"ERROR: {exc.detail}"
            yield "__ERROR__"
            return
        cmd = ["bash", "-lc", command]
    elif component in {"legacy", "hermes"}:
        cmd = ["bash", "-lc", "curl -fsSL https://raw.githubusercontent.com/NousResearch/hermes-agent/main/scripts/install.sh | bash"]
    elif component in _INSTALLABLE:
        async for event in _npm_install_stream(component, _INSTALLABLE[component]):
            yield event
        return
    else:
        cmd = ["bash", "-lc", "curl -fsSL https://raw.githubusercontent.com/NousResearch/hermes-agent/main/scripts/install.sh | bash"]

    # The selected Git repository may use private transport credentials.
    yield f"> install {component}"
    env = {**os.environ}
    home = Path.home()
    extra = [
        str(root / "server" / ".venv" / "bin"),
        str(root / "server" / ".venv" / "Scripts"),
        str(home / ".bun" / "bin"),
        str(home / ".hermes" / "bin"),
        str(home / ".hermes" / "node" / "bin"),
        str(home / ".local" / "bin"),
        "/usr/local/bin",
        "/usr/bin",
    ]
    env["PATH"] = os.pathsep.join(dict.fromkeys(p for p in extra + env.get("PATH", "").split(os.pathsep) if p))
    env.setdefault("HOME", str(home))

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=env,
            **no_window_kwargs(),
        )
        assert proc.stdout is not None
        async for raw in proc.stdout:
            line = raw.decode("utf-8", errors="replace").rstrip()
            if line:
                yield f"{line}"
        await proc.wait()
        if proc.returncode == 0:
            yield ""
            yield f"✓ {component} installed / repaired."
            yield "__DONE__"
        else:
            yield f"✗ installer exited with code {proc.returncode}"
            yield "__ERROR__"
    except Exception as exc:
        yield f"ERROR: {exc}"
        yield "__ERROR__"


async def _npm_install_stream(agent: str, package: str) -> AsyncGenerator[str, None]:
    npm = _npm_bin()
    if not npm:
        yield "ERROR: npm not found. Please install Node.js first."
        yield "Download: https://nodejs.org/"
        return

    # Build a rich PATH so npm can find node and write to the right global prefix.
    env = {**os.environ}
    home = Path.home()
    extra = [
        str(home / ".hermes" / "node" / "bin"),
        str(home / ".local" / "bin"),
        "/usr/local/bin",
        "/usr/bin",
    ]
    path_parts = extra + env.get("PATH", "").split(os.pathsep)
    env["PATH"] = os.pathsep.join(dict.fromkeys(p for p in path_parts if p))
    env.setdefault("HOME", str(home))

    cmd = [npm, "install", "-g", package]
    yield f"> {' '.join(cmd)}"

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=env,
            **no_window_kwargs(),
        )
        assert proc.stdout is not None
        async for raw in proc.stdout:
            line = raw.decode("utf-8", errors="replace").rstrip()
            if line:
                yield f"{line}"
        await proc.wait()
        if proc.returncode == 0:
            yield ""
            yield f"✓ {package} installed successfully."
            yield "__DONE__"
        else:
            yield f"✗ npm exited with code {proc.returncode}"
            yield "__ERROR__"
    except Exception as exc:
        yield f"ERROR: {exc}"
        yield "__ERROR__"


async def _install_stream(agent: str) -> AsyncGenerator[str, None]:
    if agent in _COMPONENTS:
        async for event in _component_install_stream(agent):
            yield event
        return

    supported = sorted(_COMPONENTS)
    yield f"ERROR: unknown agent/component '{agent}'. Supported: {', '.join(supported)}"


# ── 路由用的业务入口（路由函数体原样下沉）──────────────────────────────

def setup_status():
    """Return whether the first-run wizard needs to run and what's configured."""
    from app.core.config import settings as _cfg
    from app.services.agent_backends import catalog, locate

    cfg = _hs.load()
    setup_done: bool = bool(cfg.get("setup_done"))

    # Password is either in hub_settings.json or the startup .env
    password_set: bool = bool(
        cfg.get("password_hash") or _cfg.admin_password_hash
    )

    # 五家都探测（键沿用老的执行器名：前端按 ivyea-agent 认 IvyeaAgent）
    agents_found = {catalog.runner_of(a): bool(locate.find(a)) for a in catalog.AGENTS}
    agents_found["ivyea-agent"] = agents_found.get("ivyea-agent") or bool(_ivyea_bin())
    any_agent_found = any(agents_found.values())
    from app.services import image_model

    # Trigger the wizard only for genuine fresh installs.
    needs_setup = not setup_done and not password_set

    return {
        "needs_setup": needs_setup,
        "setup_done": setup_done,
        "checks": {
            "password_set": password_set,
            "any_agent_found": any_agent_found,
            "agents": agents_found,
            "image_set": image_model.ready(),
            "image_source": image_model.source(),
            "image_api_set": bool(image_model.cfg()["api_key"] and image_model.cfg()["base_url"]),
        },
    }


def update_info():
    current = app_version()
    root = _runtime_root()
    supported = _windows_update_supported(root)
    fallback_url = "https://github.com/Hector-xue/IvyeaOps/releases/latest"
    result = {
        "current": current,
        "latest": "",
        "update_available": False,
        "release_url": fallback_url,
        "platform_update_supported": supported,
        "detail": "已是最新版本",
    }

    try:
        req = urllib.request.Request(
            _LATEST_RELEASE_API,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "IvyeaOps-update-check",
            },
        )
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as exc:
        result["detail"] = f"暂时无法检测新版本：{exc}"
        return result

    latest = str(data.get("tag_name") or "")
    release_url = str(data.get("html_url") or fallback_url)
    result["latest"] = latest
    result["release_url"] = release_url

    current_v = _version_tuple(current)
    latest_v = _version_tuple(latest)
    available = bool(current_v and latest_v and latest_v > current_v)
    result["update_available"] = available
    if available:
        if supported:
            result["detail"] = f"发现新版本 {latest}"
        else:
            result["detail"] = f"发现新版本 {latest}，请在独立目录按隔离升级指南核对，禁止覆盖更新"
    return result


def start_windows_update():
    """Launch the Windows x64 updater GUI from inside the running app.

    The updater stops this backend process, so this endpoint only starts the
    detached updater and returns immediately.
    """
    root = _runtime_root()
    if not _windows_update_supported(root):
        raise ServiceError(400, "已有安装禁止原地更新，请查阅隔离升级指南。")

    script = root / "scripts" / "windows-action-gui.ps1"
    if not script.is_file():
        raise ServiceError(404, f"更新窗口脚本不存在：{script}")

    ps = _powershell_bin()
    if not ps:
        raise ServiceError(500, "PowerShell 不可用，无法启动更新窗口。")

    # The updater is a *visible* WinForms window (it shows the progress bar) and
    # it STOPS this backend mid-way. So it must be:
    #   - visible: do NOT pass -WindowStyle Hidden / CREATE_NO_WINDOW, or the
    #     progress window never appears.
    #   - detached: DETACHED_PROCESS + CREATE_NEW_PROCESS_GROUP so killing this
    #     backend doesn't kill the updater (previously CREATE_NO_WINDOW kept it as
    #     a child, so stopping the service also stopped the updater — no progress,
    #     service never actually stopped/updated).
    cmd = [
        ps,
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script),
        "-Mode",
        "update",
    ]
    creationflags = 0
    if sys.platform == "win32":
        creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen(
            cmd,
            cwd=str(root),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=creationflags,
        )
    except Exception as exc:
        raise ServiceError(500, f"启动更新失败：{exc}") from exc

    return {"ok": True, "detail": "更新窗口已启动。"}


def update_download():
    """Start downloading the latest Windows x64 bundle in the background."""
    root = _runtime_root()
    if not _windows_update_supported(root):
        raise ServiceError(400, "已有安装禁止原地更新，请查阅隔离升级指南。")
    with _UPDATE_LOCK:
        if _UPDATE_STATE["phase"] == "downloading":
            return {"ok": True, "detail": "已在下载中"}
        target = ""
        try:
            req = urllib.request.Request(_LATEST_RELEASE_API,
                                         headers={"Accept": "application/vnd.github+json",
                                                  "User-Agent": "IvyeaOps-updater"})
            with urllib.request.urlopen(req, timeout=6) as resp:
                target = str(json.loads(resp.read().decode("utf-8", "replace")).get("tag_name") or "")
        except Exception:  # noqa: BLE001 — tag is cosmetic; download still proceeds
            logger.debug("urllib.request.Request 失败（旁路，已忽略）", exc_info=True)
        dest = Path(tempfile.gettempdir()) / "IvyeaOps-update.zip"
        _UPDATE_STATE.update(phase="downloading", percent=0, downloaded=0, total=0,
                             error="", zip_path="", target=target)
        threading.Thread(target=_update_download_worker, args=(_UPDATE_ZIP_URL, dest),
                         daemon=True, name="ivyea-update-download").start()
    return {"ok": True, "target": target}


def update_install():
    """Spawn the detached updater using the pre-downloaded zip. It stops this
    backend, copies program files (keeping data/config), and restarts — the
    frontend keeps polling /api/health until the new version answers."""
    root = _runtime_root()
    if not _windows_update_supported(root):
        raise ServiceError(400, "已有安装禁止原地更新，请查阅隔离升级指南。")
    # Guard against a double-install: two concurrent updaters race on
    # IvyeaOpsServer.exe — the 2nd hits a sharing violation (robocopy exit 11) and
    # reports a scary failure even though the 1st succeeded. Atomically flip to
    # "installing" so a second call is a no-op.
    with _UPDATE_LOCK:
        if _UPDATE_STATE["phase"] == "installing":
            return {"ok": True, "detail": "已在安装中"}
        if _UPDATE_STATE["phase"] != "downloaded" or not _UPDATE_STATE["zip_path"]:
            raise ServiceError(400, "安装包尚未下载完成。")
        _UPDATE_STATE["phase"] = "installing"
    script = root / "scripts" / "update-exe.ps1"
    if not script.is_file():
        raise ServiceError(404, f"更新脚本不存在：{script}")
    ps = _powershell_bin()
    if not ps:
        raise ServiceError(500, "PowerShell 不可用。")

    # Breadcrumb: record that install was triggered BEFORE spawning, so even if the
    # updater process never starts there's evidence (the earlier "no update.log at
    # all" meant the updater never ran — invisible/swallowed).
    log_path = root / "logs" / "update.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(f"\n[update_install] triggered; ps={ps}; script={script}; "
                     f"zip={_UPDATE_STATE['zip_path']}\n")
    except Exception:
        logger.debug("log_path.parent.mkdir 失败（旁路，已忽略）", exc_info=True)

    # Launch via `cmd /c start` rather than a hidden detached Popen: `start` makes
    # the updater a brand-new independent process (survives this backend being
    # stopped mid-update — a hidden DETACHED child could be cascade-killed by a job
    # object), and it runs in a VISIBLE window WITHOUT -NonInteractive, so on error
    # it pauses on screen instead of vanishing silently. The in-app modal still
    # polls /api/health for completion.
    inner = (f'"{ps}" -NoProfile -ExecutionPolicy Bypass -File "{script}" '
             f'-ZipPath "{_UPDATE_STATE["zip_path"]}"')
    try:
        if sys.platform == "win32":
            # `start "<title>" /min <cmd>` — cmd's start launches powershell as an
            # independent process in its own (minimized) window, then cmd exits.
            subprocess.Popen(f'start "IvyeaOps 更新" /min {inner}', cwd=str(root), shell=True)
        else:
            subprocess.Popen([ps, "-File", str(script), "-ZipPath", _UPDATE_STATE["zip_path"]],
                             cwd=str(root))
    except Exception as exc:  # noqa: BLE001
        _UPDATE_STATE["phase"] = "downloaded"  # let the user retry
        raise ServiceError(500, f"启动安装失败：{exc}") from exc
    return {"ok": True, "detail": "正在安装，服务即将重启。"}


def setup_complete():
    """Mark the first-run wizard as complete."""
    _hs.save({"setup_done": True})
    return {"ok": True}


def update_progress() -> dict:
    """下载 / 安装进度的快照（前端轮询）。"""
    return dict(_UPDATE_STATE)
