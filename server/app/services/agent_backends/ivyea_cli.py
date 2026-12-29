"""IvyeaAgent 命令行（``ivyea chat -p``）输出的解析：stream-json 事件流、从会话里捞完整报告。

审计（runners / asin_audit / ad_audit）和 IvyeaAgent 适配器都要用。放在适配器包里最底层，
谁都能引用、它不引用业务模块（以前放在 runners / asin_audit，适配器一引用就绕成环）。
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("ivyea.services.agent_backends.ivyea_cli")

# ── `ivyea chat --help`：判断新版（支持 --output-format stream-json）还是旧版 ──────

_HELP_CACHE: Dict[str, str] = {}


def chat_help(binary: str) -> str:
    """``ivyea chat --help`` 的文本（按可执行文件缓存）；失败返回空串。"""
    if binary in _HELP_CACHE:
        return _HELP_CACHE[binary]
    from app.core.proc import no_window_kwargs

    from .cli_stream import build_env
    try:
        proc = subprocess.run([binary, "chat", "--help"], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=30, env=build_env(binary), **no_window_kwargs())
        text = (proc.stdout or "") + (proc.stderr or "")
    except (OSError, subprocess.SubprocessError):
        text = ""
    _HELP_CACHE[binary] = text
    return text


def stream_json_supported(binary: str) -> bool:
    return "--output-format" in chat_help(binary)


def permission_args(binary: str, *, write: bool) -> List[str]:
    """``ivyea chat -p`` 的无人值守审批档。

    - 不许写：``default``（写工具一出现就终止整轮），比 policy 更保守，不依赖用户配没配 policy.json；
    - 许写：默认 ``approve-all``（广告审计的 xlsx 方案要写文件）。运维在 ~/.ivyea/policy.json 配好
      写根 / 命令白名单后，可设环境变量 ``IVYEA_OPS_IVYEA_PERMISSION_MODE=policy`` 切到 policy 档
      （单个工具被拒不终止整轮）；老版本命令行不认 ``--permission-mode`` 时退回 ``--approve-all``。
    """
    has_mode = "--permission-mode" in chat_help(binary)
    if not write:
        return ["--permission-mode", "default"] if has_mode else []
    mode = (os.environ.get("IVYEA_OPS_IVYEA_PERMISSION_MODE") or "approve-all").strip().lower()
    if mode == "policy" and has_mode:
        return ["--permission-mode", "policy"]
    return ["--approve-all"]


def has_trusted_data_source() -> bool:
    """IvyeaAgent 自己的 ~/.ivyea/mcp.json 里有没有至少一个 ``"trusted": true`` 的数据源。

    无人值守取证（审计抓页面 / 评论）要它：没有的话每次调用都卡在审批上，最后只能写推断版。
    同机读配置，读不了按没有处理。
    """
    try:
        path = Path.home() / ".ivyea" / "mcp.json"
        if not path.is_file():
            return False
        data = json.loads(path.read_text(encoding="utf-8"))
        servers = (data or {}).get("mcpServers") or {}
        return any(isinstance(s, dict) and s.get("trusted") for s in servers.values())
    except (OSError, ValueError, AttributeError):
        return False


# ---------------------------------------------------------------------------
# ivyea-agent stream-json 解析：把 NDJSON 事件流还原成 最终文本 + 过程事件 + 花费。
# 事件 schema 对齐 Claude Code：system/init → assistant(text/tool_use) →
# user(tool_result) → result（费用字段是 total_cost_cny，人民币）。
# 非 JSON 行（stderr 混入/旧版纯文本）一律跳过；没有 result 事件时降级为原文透传。
# ---------------------------------------------------------------------------

_TOOL_RESULT_KEEP = 2000   # steps 里工具结果保留的最大字符（防 steps.json 爆炸）


class StreamJsonParser:
    """行缓冲增量解析器。feed() 喂原始 chunk，随时读 .events / .progress / .result_event。"""

    def __init__(self) -> None:
        self._buf = ""
        self.events: List[Dict[str, Any]] = []   # 压缩后的过程事件（tool_use/tool_result/text）
        self.progress: str = ""                  # 最近一次人读进度（"正在调用 xxx…"）
        self.result_event: Optional[Dict[str, Any]] = None
        self.session_id: str = ""
        self.saw_json = False                    # 是否见过任何合法事件（判定新旧 CLI）

    def feed(self, chunk: str) -> None:
        self._buf += chunk
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            self._handle_line(line.strip())

    def close(self) -> None:
        if self._buf.strip():
            self._handle_line(self._buf.strip())
        self._buf = ""

    def _handle_line(self, line: str) -> None:
        if not line.startswith("{"):
            return
        try:
            ev = json.loads(line)
        except ValueError:
            return
        if not isinstance(ev, dict):
            return
        et = ev.get("type")
        if et == "system" and ev.get("subtype") == "init":
            self.saw_json = True
            self.session_id = str(ev.get("session_id") or "")
            return
        if et == "assistant":
            self.saw_json = True
            for block in (ev.get("message") or {}).get("content") or []:
                if block.get("type") == "tool_use":
                    self.events.append({"type": "tool_use", "id": block.get("id") or "", "name": block.get("name") or "",
                                        "input": block.get("input") or {}})
                    self.progress = f"正在调用 {block.get('name') or '工具'}…"
                elif block.get("type") == "text" and (block.get("text") or "").strip():
                    self.events.append({"type": "text", "text": block["text"]})
            return
        if et == "user":
            for block in (ev.get("message") or {}).get("content") or []:
                if block.get("type") == "tool_result":
                    self.events.append({
                        "type": "tool_result", "tool_use_id": block.get("tool_use_id") or "",
                        "is_error": bool(block.get("is_error")),
                        "content": str(block.get("content") or "")[:_TOOL_RESULT_KEEP],
                    })
            return
        if et == "result":
            self.saw_json = True
            self.result_event = ev

    @property
    def final_text(self) -> str:
        return str((self.result_event or {}).get("result") or "")

    @property
    def cost_cny(self) -> Optional[float]:
        v = (self.result_event or {}).get("total_cost_cny")
        try:
            return float(v) if v is not None else None
        except (TypeError, ValueError):
            return None



# ── 从 IvyeaAgent 的回合里挑出真正的报告 ────────────────────────────────────
# token 流只是最后一轮，正文常在更早一轮（实测 823 秒只流回 159 字的收尾句）。

JSON_FENCE_RE = re.compile(r"```json\s*\n(?P<body>.*?)\n```", re.DOTALL | re.IGNORECASE)


def sessions_dir() -> Path:
    """IvyeaAgent 的会话目录：优先它 /health 报的 data_dir，退回 ~/.ivyea。"""
    try:
        from app.services import ivyea_agent_service
        data_dir = (ivyea_agent_service.availability().get("health") or {}).get("data_dir")
        if data_dir:
            return Path(data_dir) / "sessions"
    except Exception:  # noqa: BLE001
        logger.debug("读 agent data_dir 失败（旁路）", exc_info=True)
    return Path.home() / ".ivyea" / "sessions"


def best_report_from_messages(messages: List[Dict[str, Any]]) -> str:
    """一回合的消息里哪条是报告：优先最后一条带 ```json``` 块的，否则最长的助手文本。"""
    texts: List[str] = []
    for m in messages or []:
        if not isinstance(m, dict) or m.get("role") != "assistant":
            continue
        c = m.get("content")
        if isinstance(c, str) and c.strip():
            texts.append(c)
    if not texts:
        return ""
    with_json = [t for t in texts if JSON_FENCE_RE.search(t)]
    return max(with_json or texts, key=len)


def report_from_session(session_id: str) -> str:
    """读落盘的完整会话挑报告（serve 在发 final 之前已经落盘）。"""
    try:
        sp = sessions_dir() / f"{session_id}.json"
        if not sp.is_file():
            return ""
        data = json.loads(sp.read_text(encoding="utf-8", errors="replace"))
        return best_report_from_messages(data.get("messages") or [])
    except (OSError, ValueError):
        return ""
