"""Shared agent-runner helpers used by audit services.

The IvyeaOps workbench spawns agent CLIs (hermes / codex / claude) as
subprocesses to execute skills. Both the ASIN audit and the ad-report audit
share the same runner selection and invocation logic, so we lift it into a
standalone module.

Design notes
------------
- systemd runs the service with a minimal PATH that misses ~/.hermes/node/bin
  and ~/.local/bin, so we search a richer list ourselves via ``_find_bin``.
- ``_resolve_runner`` picks the first available CLI from ``RUNNER_ORDER``.
- ``runner_status`` exposes availability info for the UI selector.
- ``build_child_env`` prepares the env for the child process so the runner
  can spawn its own helpers (claude spawns node, hermes reads ~/.hermes, etc).
"""
from __future__ import annotations

import logging
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("ivyea.services.runners")

def _extra_paths() -> list[str]:
    """PATH dirs that hold agent CLIs beyond systemd's minimal default.

    Sources, in order:
      1. hub_settings (hermes_node_bin, bun_bin)
      2. ~/.hermes/node/bin and ~/.local/bin (works for non-root installs)
      3. The standard /usr/local/bin and /usr/bin.
    """
    from app.core import integrations
    return [
        *integrations.extra_path_dirs(),
        str(Path.home() / ".hermes" / "node" / "bin"),
        str(Path.home() / ".local" / "bin"),
        "/usr/local/bin",
        "/usr/bin",
    ]

# 全局智能体不可用时「自动」按这个顺序找替补。Hermes / Antigravity 不当替补（只在用户选了它时用），
# 免得一个没人维护的路径悄悄接手审计。
RUNNER_ORDER = ("ivyea-agent", "codex", "claude")
# 用户能在审计选择器里手动选的（2026-12-09 起五家全部可选，跟系统配置 → 智能体 一致）。
SELECTABLE = ("ivyea-agent", "claude", "codex", "antigravity", "hermes")

# Human-friendly labels shown in the UI selector.
RUNNER_LABELS = {
    "ivyea-agent": "IvyeaAgent（自托管 · 亚马逊域 · 自带 MCP）",
    "claude": "Claude Code",
    "codex":  "Codex（OpenAI）",
    "antigravity": "Antigravity（Google）",
    "hermes": "Hermes",
}


def _find_bin(name: str) -> Optional[str]:
    """执行器的可执行文件。五家 Agent 统一问 agent_backends.locate（全仓库一份搜索规则）。"""
    from app.services.agent_backends import catalog, locate
    agent_id = catalog.agent_of(name)
    if agent_id in catalog.AGENTS:
        return locate.find(agent_id)
    # 其余（kiro-cli）沿用老规则：显式路径 → PATH → 常见目录
    from app.core import integrations
    direct_lookup = {"kiro-cli": integrations.kiro_cli_bin}.get(name)
    if direct_lookup:
        configured = direct_lookup()
        if configured:
            return configured
    p = shutil.which(name)
    if p:
        return p
    win = sys.platform == "win32"
    candidates = [name, name + ".exe", name + ".cmd", name + ".bat"] if win else [name]
    for root in _extra_paths():
        for n in candidates:
            cand = Path(root) / n
            if cand.is_file() and (win or os.access(cand, os.X_OK)):
                return str(cand)
    return None


def _resolve_runner() -> tuple[Optional[str], Optional[str]]:
    """Return ``(runner_name, absolute_path)`` for the first available CLI."""
    for name in RUNNER_ORDER:
        p = _find_bin(name)
        if p:
            return name, p
    return None, None


# ivyea-agent ≥1.2.0 支持 `chat -p --output-format stream-json`（NDJSON 事件，对齐
# Claude Code）。用 `chat --help` 探测一次并缓存，旧版自动回退纯文本 argv。
def _ivyea_chat_help(binary: str) -> str:
    """Return (cached) `ivyea chat --help` text; empty string on any failure."""
    from app.services.agent_backends import ivyea_cli
    return ivyea_cli.chat_help(binary)


def ivyea_stream_json_supported(binary: str) -> bool:
    return "--output-format" in _ivyea_chat_help(binary)


def _ivyea_permission_args(binary: str) -> List[str]:
    """无人值守审批档：默认 --approve-all（与历史行为一致，xlsx 方案等需要写文件）。
    运维在 ~/.ivyea/policy.json 配好写根/命令白名单后，可设环境变量
    IVYEA_OPS_IVYEA_PERMISSION_MODE=policy 切到 policy 档（单工具拒绝不终止整轮）。"""
    mode = (os.environ.get("IVYEA_OPS_IVYEA_PERMISSION_MODE") or "approve-all").strip().lower()
    if mode == "policy" and "--permission-mode" in _ivyea_chat_help(binary):
        return ["--permission-mode", "policy"]
    return ["--approve-all"]


def _external_prompt(prompt: str) -> str:
    """外部智能体的审计提示词：补一段共享层用法（数据源工具在 ivyea-ops 这组 MCP 里、记忆共享）。"""
    from app.services.shared_layer.guide import for_external
    return f"{for_external('')}\n\n---\n\n{prompt}"


async def prepare(runner: str) -> None:
    """跑外部智能体之前确保它接上了 ops 共享层（数据源直通 + 共享记忆）。接不上不挡任务，只记日志。"""
    from app.services.agent_backends import catalog
    agent_id = catalog.agent_of(runner)
    if agent_id == "ivyea" or agent_id not in catalog.AGENTS:
        return
    from app.services.shared_layer import connect
    state = await connect.ensure(agent_id)
    if not state.get("connected"):
        logger.warning("%s 没接上共享层，审计可能取不到数据：%s", runner, state.get("error"))


def _build_runner_cmd(runner: str, binary: str, prompt: str) -> List[str]:
    """Build the subprocess argv for the given runner + prompt."""
    if runner != "ivyea-agent":
        prompt = _external_prompt(prompt)
    if runner == "ivyea-agent":
        # -p: 非交互一次性，结果打 stdout。新版走 stream-json 拿结构化过程事件。
        argv = [binary, "chat", "-p", prompt, *_ivyea_permission_args(binary)]
        if ivyea_stream_json_supported(binary):
            argv += ["--output-format", "stream-json"]
        return argv
    if runner == "hermes":
        # -z: one-shot prompt, reply to stdout, no TUI.
        return [binary, "-z", prompt]
    if runner == "codex":
        # exec: 非交互。审计目录不是 git 仓库，不加 --skip-git-repo-check 会直接拒绝运行。
        return [binary, "exec", "--skip-git-repo-check", prompt]
    if runner == "antigravity":
        # -p 必须用 = 连写（分开写会把下一个参数当成提示词）；无人值守要放行工具
        return [binary, "--dangerously-skip-permissions", f"-p={prompt}"]
    # claude
    return [binary, "--print", "--permission-mode", "bypassPermissions", prompt]


def runner_status() -> List[Dict[str, Any]]:
    """Report availability of each runner for the UI selector.

    Returns a list starting with an ``auto`` row (indicating which runner
    auto-pick would resolve to), followed by one row per canonical runner.
    """
    rows: List[Dict[str, Any]] = []
    for name in SELECTABLE:
        p = _find_bin(name)
        rows.append({
            "name": name,
            "label": RUNNER_LABELS.get(name, name),
            "available": bool(p),
            "path": p,
            "reason": None if p else "未安装",
        })
    auto_name, _ = _resolve_auto()
    rows.insert(0, {
        "name": "auto",
        "label": f"自动（当前：{auto_name or '无可用'}）",
        "available": auto_name is not None,
        "path": None,
        "reason": None if auto_name else "未找到任何可用的 CLI",
        "auto_resolved_to": auto_name,
    })
    return rows


def _audit_default_runner() -> str:
    """审计「自动」用谁：系统配置里单独指定过（audit_default_runner）就用它，否则跟随全局智能体。

    旧配置里存的 hermes 仍按 IvyeaAgent 处理：2026-08 起它一直被当作 IvyeaAgent，
    不做设置的老用户升级后不能突然换到 Hermes 上跑。
    """
    try:
        from app.core import hub_settings as _hs
        name = str(_hs.get("audit_default_runner") or "").strip().lower()
    except Exception:
        name = ""
    if name == "hermes":
        return "ivyea-agent"
    if name:
        return name
    try:
        from app.services.agent_backends import catalog, registry
        return catalog.runner_of(registry.current_id())
    except Exception:  # noqa: BLE001
        return "ivyea-agent"


def _resolve_auto() -> tuple[Optional[str], Optional[str]]:
    """Auto-pick: configured default first, then RUNNER_ORDER."""
    default = _audit_default_runner()
    for cand in [default, *RUNNER_ORDER]:
        if not cand:
            continue
        p = _find_bin(cand)
        if p:
            return cand, p
    return None, None


def resolve_with_pref(pref: str) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Resolve a runner preference to ``(runner_name, binary_path, error)``.

    ``pref`` may be ``"auto"`` or one of :data:`RUNNER_ORDER`.
    Returns ``(name, path, None)`` on success; ``(None, None, error_message)``
    on failure.
    """
    pref = (pref or "auto").lower()
    if pref == "auto":
        name, path = _resolve_auto()
        if not name:
            return None, None, "no agent CLI is available on this host"
        return name, path, None
    if pref in SELECTABLE:
        path = _find_bin(pref)
        if not path:
            return None, None, f"runner '{pref}' is not available"
        return pref, path, None
    return None, None, f"unknown runner: {pref}"


def build_child_env(runner_bin: str) -> Dict[str, str]:
    """Prepare the env for a runner subprocess.

    - Prepends the runner's own directory to ``PATH`` so it can spawn helpers
      (claude spawns node, hermes spawns MCP servers, etc).
    - Ensures ``HOME`` is set (systemd minimal env can drop it).
    - Sets ``IS_SANDBOX=1`` so claude's --dangerously-skip-permissions check
      doesn't refuse when running as root.
    """
    # 从 os.environ 全量复制改成走 core.proc.child_env：这条路径跑的是 AI 自己
    # 决定的工具调用（hermes/claude/codex + 它们再拉起的 MCP server），是整个
    # 系统里最不该看到 IVYEA_OPS_SECRET 的地方 —— 拿到它就能伪造管理员会话。
    from app.core.proc import child_env as _scrubbed_env
    child_env = _scrubbed_env()
    bin_dir = str(Path(runner_bin).parent)
    if bin_dir not in child_env.get("PATH", "").split(os.pathsep):
        child_env["PATH"] = bin_dir + os.pathsep + child_env.get("PATH", "")
    child_env.setdefault("HOME", str(Path.home()))
    child_env.setdefault("IS_SANDBOX", "1")
    return child_env


# ivyea-agent stream-json 解析搬到了 agent_backends/ivyea_cli（适配器也要用，放这儿会绕成环）。
from app.services.agent_backends.ivyea_cli import StreamJsonParser as IvyeaStreamJsonParser  # noqa: E402


def extract_runner_output(runner: str, raw: str) -> Dict[str, Any]:
    """统一的 runner stdout 后处理。

    返回 {"text", "events", "cost_cny", "session_id", "structured"}：
    - ivyea-agent 且 stdout 是 stream-json → text=result 事件里的最终答案，
      events=过程事件（工具调用/结果/中间文本），structured=True。
    - 其它 runner / 旧版纯文本 / 解析不出 result → text=原文透传，structured=False。
    """
    if runner == "ivyea-agent" and '"type"' in raw:
        # 不按首行判定（stderr 告警可能混在最前面），解析器本身会跳过所有非 JSON 行。
        p = IvyeaStreamJsonParser()
        p.feed(raw)
        p.close()
        if p.result_event is not None:
            return {"text": p.final_text, "events": p.events, "cost_cny": p.cost_cny,
                    "session_id": p.session_id, "structured": True}
    return {"text": raw, "events": [], "cost_cny": None, "session_id": "", "structured": False}
