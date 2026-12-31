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
import hashlib
import http.client
import re
import os
import shlex
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import AsyncGenerator
from app.core import hub_settings as _hs
from app.core import windows_update as desktop
from app.services import update_sources as sources
from app.core.version import app_version, runtime_root

logger = logging.getLogger("ivyea.services.setup_service")

# Mapping from the agent name the frontend sends to the npm package to install.
_INSTALLABLE: dict[str, str] = {
    "codex":  "@openai/codex",
    "claude": "@anthropic-ai/claude-code",
}
_COMPONENTS = {"ivyea-agent", "legacy", "hermes", "codex", "claude", "all"}
_windows_asset = sources.windows_asset


def _version_tuple(value: str) -> tuple[int, int, int] | None:
    match = re.fullmatch(r"[vV]?(\d{1,9})\.(\d{1,9})\.(\d{1,9})(?:\+[a-zA-Z0-9.-]+)?", (value or "").strip())
    return tuple(map(int, match.groups())) if match else None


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
        return runtime_root()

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
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return False
    try:
        desktop.eligible(root, settings.data_dir)
        return True
    except (RuntimeError, OSError, ValueError, KeyError):
        return False


_UPDATE_LOCK = threading.Lock()
_UPDATE_STATE: dict = {"phase": "idle", "percent": 0, "downloaded": 0, "total": 0,
                       "error": "", "target": ""}
_CANDIDATE: Path | None = None
_CANDIDATE_PROOF = ""
_CANDIDATE_DIGEST = ""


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


def _slots(home, size):
    slots = home / desktop.SLOTS
    slots.mkdir(mode=0o700, exist_ok=True)
    desktop.check(slots.resolve() == slots and not desktop.link(slots), "程序目录异常")
    desktop.check(shutil.disk_usage(slots).free > size + 128 * 1024**2, "程序盘空间不足")
    return slots


def _write_block(output, block, value, size):
    done = output.tell() + len(block)
    desktop.check(done <= size, "安装包长度异常")
    output.write(block)
    value.update(block)
    _UPDATE_STATE.update(downloaded=done, percent=min(99, done * 100 // size))


def _download(url, tag, size, digest, path):
    # Both locations must serve the exact bytes selected during the original check.
    backup = sources.download_url(tag, not url.startswith(sources.BASE))
    for attempt, address in enumerate((url, backup)):
        value = hashlib.sha256()
        req = urllib.request.Request(address, headers={"User-Agent": "IvyeaOps-updater"})
        _UPDATE_STATE.update(source="ivyea" if address.startswith(sources.BASE) else "github",
                             downloaded=0, percent=0)
        with path.open("wb") as output:
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    while block := resp.read(512 * 1024):
                        try:
                            _write_block(output, block, value, size)
                        except OSError as exc:
                            raise RuntimeError("保存安装包失败，请检查磁盘空间和写入权限。") from exc
            except (OSError, http.client.HTTPException) as exc:
                if isinstance(exc, urllib.error.HTTPError):
                    exc.close()
                if not attempt:
                    continue
                raise RuntimeError("下载中断，请重试或导入本地安装包。") from exc
            if not attempt and output.tell() < size:
                continue
            desktop.check(output.tell() == size and value.hexdigest() == digest, "安装包长度或摘要不符")
            return


def _update_download_worker(home, tag, url, size, digest, staged=None):
    global _CANDIDATE, _CANDIDATE_PROOF, _CANDIDATE_DIGEST
    slot = None
    try:
        with staged or tempfile.TemporaryDirectory(dir=_slots(home, size)) as staging:
            path = Path(staging) / "update.zip"
            if not staged:
                _download(url, tag, size, digest, path)
            _UPDATE_STATE.update(verifying=True)
            with path.open("rb") as package:
                # Verify the same file handle used for extraction after the worker handoff.
                actual = hashlib.sha256()
                while block := package.read(1024 * 1024):
                    actual.update(block)
                desktop.check(package.tell() == size and actual.hexdigest() == digest, "安装包内容已改变。")
                if (_CANDIDATE and _CANDIDATE_DIGEST == digest and _CANDIDATE.parent == home / desktop.SLOTS
                        and _CANDIDATE.name.startswith(tag + "-")
                        and desktop.file_proof(_CANDIDATE) == _CANDIDATE_PROOF):
                    with _UPDATE_LOCK:
                        _UPDATE_STATE.update(phase="downloaded", percent=100, verifying=False)
                    return
                slot = Path(tempfile.mkdtemp(prefix=tag + "-", dir=home / desktop.SLOTS))
                package.seek(0)
                with zipfile.ZipFile(package) as zf:
                    _check_generation(zf)
                    desktop.extract(zf, slot, tag)
        verified = desktop.file_proof(slot)
        with _UPDATE_LOCK:
            _CANDIDATE_DIGEST = digest
            _CANDIDATE_PROOF = verified
            _CANDIDATE = slot
            _UPDATE_STATE.update(phase="downloaded", percent=100, verifying=False)
    except Exception as exc:
        logger.warning("工作台下载或校验失败 (%s)", type(exc).__name__)
        if slot:
            try:
                shutil.rmtree(slot)
            except OSError:
                logger.warning("未能回收本次未完成的程序包")
        _UPDATE_STATE.update(phase="error", verifying=False, error=str(exc) if isinstance(exc, RuntimeError)
                             else "无法解压或校验安装包，请检查文件和磁盘空间。")


def _begin_transfer(tag, size, source, digest):
    with _UPDATE_LOCK:
        phase = _UPDATE_STATE["phase"]
        if phase == "installing":
            raise ServiceError(409, "正在安装，请等待工作台重启。")
        if phase in ("downloading", "downloaded"):
            if (_UPDATE_STATE["target"] == tag and source != "local"
                    and _UPDATE_STATE.get("_digest") == digest):
                return False
            if phase == "downloading":
                raise ServiceError(409, "已有安装包正在准备中。")
        _UPDATE_STATE.update(_digest=digest, phase="downloading", percent=0, downloaded=0, total=size,
                             error="", target=tag, source=source, verifying=False)
        return True


def _start_worker(*args):
    try:
        threading.Thread(target=_update_download_worker, args=args, daemon=True,
                         name="ivyea-update-download").start()
    except RuntimeError as exc:
        _UPDATE_STATE.update(phase="error", error="更新未启动。")
        raise ServiceError(500, "无法启动更新。") from exc


async def update_import(stream, length, manifest):
    """Only a signed offline manifest or a recently verified in-process release authorizes a ZIP."""
    root = _runtime_root()
    if not await asyncio.to_thread(_windows_update_supported, root):
        raise ServiceError(400, "请在原 Windows 工作台导入安装包。")
    try:
        if manifest:
            release = sources.signed_manifest(manifest.encode("ascii"))
        else:
            release = await asyncio.to_thread(sources.lookup, cached_only=True)
            if not release:
                raise ServiceError(400, "请同时选择 Windows ZIP 和官网签名清单（JSON）。")
        tag = release["tag_name"]
        _, size, digest = _windows_asset(release)
    except (ValueError, RuntimeError, KeyError, TypeError) as exc:
        raise ServiceError(400, "签名清单无效，请从官网下载同版本的 ZIP 和 JSON。") from exc
    current = _version_tuple(app_version())
    if not current or desktop.number(tag) <= current:
        raise ServiceError(409, "只能导入比当前版本更新的正式版。")
    if str(size) != str(length):
        raise ServiceError(400, "ZIP 大小与版本清单不符。")
    home = desktop.owner(root)
    _begin_transfer(tag, size, "local", digest)
    staged = None
    try:
        staged = tempfile.TemporaryDirectory(dir=_slots(home, size))
        value = hashlib.sha256()
        with (Path(staged.name) / "update.zip").open("xb") as output:
            async for block in stream:
                if block:
                    await asyncio.to_thread(_write_block, output, block, value, size)
            desktop.check(output.tell() == size and value.hexdigest() == digest,
                          "ZIP 与清单不符，请重新下载。")
        _start_worker(home, tag, "", size, digest, staged)
        return {"ok": True, "target": tag}
    except BaseException as exc:
        _UPDATE_STATE.update(phase="error", error="未能完成导入。")
        if staged:
            staged.cleanup()
        if not isinstance(exc, Exception) or isinstance(exc, ServiceError):
            raise
        raise ServiceError(400, str(exc) if isinstance(exc, RuntimeError)
                           else "导入中断，请检查文件和磁盘空间。") from exc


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
    supported = _windows_update_supported(_runtime_root())
    result = {
        "current": current, "latest": "", "update_available": False,
        "release_url": "https://github.com/Hector-xue/IvyeaOps/releases/latest",
        "platform_update_supported": supported, "offline_import": supported,
        "detail": "", "source": "", "code": "", "retry_at": 0,
    }
    try:
        release = sources.lookup()
        latest = release["tag_name"]
        current_v = _version_tuple(current)
        latest_v = desktop.number(latest)
    except sources.Unavailable as exc:
        result.update(detail=str(exc), code=exc.code, retry_at=exc.retry_at)
        return result
    result["source"] = release["source"]
    result["latest"] = latest
    if not current_v:
        result.update(code="current_version", detail="无法识别当前工作台版本。")
    elif latest_v > current_v:
        result["update_available"] = True
        result["detail"] = (f"发现新版本 {latest}" if supported else
                            f"发现新版本 {latest}，请在运行工作台的电脑上升级。")
    elif current_v == latest_v and current.lstrip("vV") == latest[1:]:
        result["detail"] = "工作台已是最新版本"
    else:
        result["detail"] = f"当前工作台 {current}，最新正式版 {latest}"
    return result


def start_windows_update():
    """Legacy separate wizard. Configured desktops use the verified in-app transaction."""
    raise ServiceError(409, "请使用左下角的检查更新，已有安装不允许使用覆盖安装脚本。")


def update_download(target: str = ""):
    root = _runtime_root()
    if not _windows_update_supported(root):
        raise ServiceError(400, "请在原工作台上核实安装和数据身份。")
    try:
        release = sources.lookup(download=True)
    except sources.Unavailable as exc:
        raise ServiceError(503, str(exc)) from exc
    tag = release["tag_name"]
    current = _version_tuple(app_version())
    if (target and target != tag) or not current or desktop.number(tag) <= current:
        raise ServiceError(409, "版本已变化，请重新检查。")
    url, size, digest = _windows_asset(release)
    home = desktop.owner(root)
    if _begin_transfer(tag, size, release["source"], digest):
        _start_worker(home, tag, url, size, digest)
    return {"ok": True, "target": tag}


def update_install(target: str = ""):
    from app.core.config import settings
    root = _runtime_root()
    if not _windows_update_supported(root):
        raise ServiceError(400, "当前安装无法安全切换。")
    with _UPDATE_LOCK:
        tag = _UPDATE_STATE["target"]
        if target and target != tag:
            raise ServiceError(409, "版本已变化，请重新检查。")
        if _UPDATE_STATE["phase"] == "installing":
            return {"ok": True, "detail": "已在安装中"}
        if _UPDATE_STATE["phase"] != "downloaded" or not _CANDIDATE:
            raise ServiceError(400, "安装包尚未下载完成。")
        _UPDATE_STATE["phase"] = "installing"
        try:
            desktop.program_files(_CANDIDATE, tag)
            if desktop.file_proof(_CANDIDATE) != _CANDIDATE_PROOF:
                _UPDATE_STATE["phase"] = "error"
                _UPDATE_STATE["error"] = "下载内容已改变，请重新下载。"
                raise ServiceError(409, _UPDATE_STATE["error"])
            desktop.launch(root, _CANDIDATE, settings.port)
        except ServiceError:
            raise
        except Exception as exc:
            _UPDATE_STATE["phase"] = "downloaded"
            raise ServiceError(409, str(exc) if isinstance(exc, RuntimeError)
                               else "暂时无法切换，请核对运行状态。") from exc
    return {"ok": True, "detail": "正在安装并重启工作台。"}


def setup_complete():
    """Mark the first-run wizard as complete."""
    _hs.save({"setup_done": True})
    return {"ok": True}


def update_progress() -> dict:
    """下载 / 安装进度的快照（前端轮询）。"""
    snapshot = dict(_UPDATE_STATE)
    snapshot.pop("_digest", None)
    if snapshot["phase"] == "idle" and sys.platform == "win32" and getattr(sys, "frozen", False):
        home = desktop.owner(_runtime_root())
        state = desktop.record(home / desktop.STATUS)
        if state and state.get("phase") in ("installing", "done", "error"):
            snapshot.update({key: state.get(key, "") for key in ("phase", "target", "error")})
    return snapshot
