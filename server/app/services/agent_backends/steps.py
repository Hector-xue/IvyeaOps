"""工具调用 → 一行人话的步骤（「读取 src/x.ts」「编辑 x +46 −3」「运行 pnpm test · 8 passed」）。**纯函数。**

各家适配器把解析出来的 ``tool_use`` / ``tool_result`` 事件交给 :func:`relay`，它发两种进度：

* ``"step"``：老的一行文字（任务台、审计只认这个，照旧）；
* ``"tool"``：结构化步骤（JSON 字符串），Bot 中控台用来画步骤清单。

**按工具名认，不按是哪一家智能体**：同一个名字（Read / shell / apply_patch）不管谁调都是同一个意思；
认不出来的一律算「调用 X」，不猜。
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Iterable, Optional

#: 动作 → 界面上的动词
VERBS: dict[str, str] = {
    "read": "读取", "edit": "编辑", "write": "新建", "run": "运行", "search": "搜索",
    "web": "联网", "plan": "更新计划", "data": "取数", "tool": "调用", "account": "换号",
}

_NAMES: dict[str, tuple[str, ...]] = {
    "read": ("read", "read_file", "readfile", "view", "view_file", "cat", "open_file", "get_file", "notebookread",
             "read_many_files"),
    "edit": ("edit", "multiedit", "multi_edit", "str_replace", "str_replace_editor", "str_replace_based_edit_tool",
             "apply_patch", "patch", "edit_file", "replace", "notebookedit", "file_change", "search_replace"),
    "write": ("write", "write_file", "create_file", "createfile", "save_file"),
    "run": ("bash", "shell", "exec", "exec_command", "run_command", "command", "terminal", "powershell",
            "local_shell", "run_shell_command", "run_terminal_command"),
    "search": ("grep", "glob", "search", "find", "ls", "list_dir", "list_files", "list_directory", "codebase_search",
               "search_files", "file_search", "ripgrep"),
    "web": ("webfetch", "web_fetch", "websearch", "web_search", "fetch", "browse", "google_web_search",
            "web_snapshot"),
    "plan": ("todowrite", "todo_write", "update_plan", "todo"),
}
_BY_NAME = {n: verb for verb, names in _NAMES.items() for n in names}

_PATH_KEYS = ("file_path", "path", "filePath", "file", "notebook_path", "target_file", "filename", "absolute_path")
_PASSED = re.compile(r"(\d+)\s+passed")
_FAILED = re.compile(r"(\d+)\s+failed")
TARGET_MAX = 90


def bare_name(name: str) -> str:
    """去掉 MCP 前缀：``mcp__ivyea-ops__ivyea_datasource_call`` / ``server.tool`` → 工具本名。"""
    n = str(name or "").strip()
    if n.startswith("mcp__"):
        n = n.split("__")[-1]
    elif "." in n and "/" not in n:
        n = n.rsplit(".", 1)[-1]
    return n


def verb_of(name: str) -> str:
    n = bare_name(name)
    low = n.lower()
    if low in _BY_NAME:
        return _BY_NAME[low]
    if low.startswith("ivyea_") or "datasource" in low or "sorftime" in low or "lingxing" in low:
        return "data"
    return "tool"


def short_path(p: str, cwd: str = "") -> str:
    """工作目录里的写相对路径；别处的只留最后三段（绝对路径对人没用，还可能露出用户名）。"""
    s = str(p or "").strip().replace("\\", "/")
    if not s:
        return ""
    base = cwd.replace("\\", "/").rstrip("/")
    if base and s.startswith(base + "/"):
        return s[len(base) + 1:]
    if s.startswith("/") or re.match(r"^[A-Za-z]:/", s):
        parts = [x for x in s.split("/") if x]
        return "…/" + "/".join(parts[-3:]) if len(parts) > 3 else "/".join(parts)
    return s


def _clip(s: str, n: int = TARGET_MAX) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _lines(s: Any) -> int:
    t = str(s or "")
    return 0 if not t else t.count("\n") + (0 if t.endswith("\n") else 1)


def _patch_counts(patch: str) -> tuple[str, int, int]:
    """统一 diff / Codex 的 ``*** Begin Patch``：第一个文件名、加几行、删几行。"""
    first, add, rm = "", 0, 0
    for line in str(patch or "").splitlines():
        m = re.match(r"^\*\*\* (?:Update|Add|Delete) File: (.+)$", line) or re.match(r"^\+\+\+ (?:b/)?(.+)$", line)
        if m:
            first = first or m.group(1).strip()
            continue
        if line.startswith("--- ") or line.startswith("*** "):
            continue
        if line.startswith("+"):
            add += 1
        elif line.startswith("-"):
            rm += 1
    return first, add, rm


def _first_str(inp: dict[str, Any], keys: Iterable[str]) -> str:
    for k in keys:
        v = inp.get(k)
        if isinstance(v, str) and v.strip():
            return v
        if isinstance(v, list) and v and all(isinstance(x, str) for x in v):
            return " ".join(v)
    return ""


def describe(name: str, inp: Any, *, cwd: str = "", sid: str = "") -> dict[str, Any]:
    """一次工具调用 → ``{id, verb, label, target, add, del, status, note, tool}``。"""
    inp = inp if isinstance(inp, dict) else {}
    verb = verb_of(name)
    tool = bare_name(name)
    target, add, rm = "", 0, 0
    if verb in ("read", "write", "edit"):
        target = short_path(_first_str(inp, _PATH_KEYS), cwd)
        if verb == "write":
            add = _lines(inp.get("content") or inp.get("contents") or inp.get("text"))
        elif verb == "edit":
            if isinstance(inp.get("edits"), list):
                for e in inp["edits"]:
                    if isinstance(e, dict):
                        rm += _lines(e.get("old_string") or e.get("old_str"))
                        add += _lines(e.get("new_string") or e.get("new_str"))
            elif any(k in inp for k in ("old_string", "new_string", "old_str", "new_str")):
                rm = _lines(inp.get("old_string") or inp.get("old_str"))
                add = _lines(inp.get("new_string") or inp.get("new_str"))
            else:
                patch = _first_str(inp, ("patch", "input", "diff"))
                if patch:
                    f, add, rm = _patch_counts(patch)
                    target = target or short_path(f, cwd)
                changes = inp.get("changes")
                if not target and isinstance(changes, list) and changes:
                    paths = [short_path(str((c or {}).get("path") or ""), cwd) for c in changes if isinstance(c, dict)]
                    paths = [p for p in paths if p]
                    if paths:
                        target = paths[0] + (f" 等 {len(paths)} 个文件" if len(paths) > 1 else "")
    elif verb == "run":
        target = _first_str(inp, ("command", "cmd", "script", "commandLine"))
        target = target.splitlines()[0] if target else ""
    elif verb == "search":
        pat = _first_str(inp, ("pattern", "query", "regex", "glob", "q"))
        where = short_path(_first_str(inp, ("path", "dir", "directory", "cwd")), cwd)
        target = " · ".join(x for x in (pat, where) if x)
    elif verb == "web":
        target = _first_str(inp, ("url", "query", "q"))
    elif verb == "plan":
        todos = inp.get("todos") or inp.get("plan") or []
        target = f"{len(todos)} 项" if isinstance(todos, list) and todos else ""
    elif verb == "data":
        target = _first_str(inp, ("tool", "name", "source", "query", "asin", "keyword"))
        target = f"{tool} · {target}" if target else tool
    else:
        target = tool
    return {"id": str(sid or ""), "verb": verb, "label": VERBS[verb], "target": _clip(target),
            "add": int(add), "del": int(rm), "status": "run", "note": "", "tool": _clip(tool, 60)}


def result_note(content: Any, ok: bool) -> str:
    """工具结果里值得挂在步骤后面的一小句：测试几个通过 / 失败。别的不摘（结果原文可能很长、可能有敏感内容）。"""
    text = str(content or "")[-4000:]
    passed, failed = _PASSED.findall(text), _FAILED.findall(text)
    parts = []
    if passed:
        parts.append(f"{passed[-1]} passed")
    if failed and failed[-1] != "0":
        parts.append(f"{failed[-1]} failed")
    if parts:
        return " · ".join(parts)
    return "" if ok else "出错了"


def legacy_text(name: str) -> str:
    return f"正在调用 {bare_name(name) or '工具'}…"


def relay(fn: Optional[Callable[[str, str], None]], events: Iterable[dict[str, Any]], *, cwd: str = "",
          legacy: Callable[[str], str] = legacy_text) -> None:
    """把解析器新出的事件发成进度。``tool_use`` → 老的一行字 + 结构化步骤；``tool_result`` → 结构化结果。"""
    if fn is None:
        return
    from .protocol import report_progress
    for ev in events:
        et = ev.get("type")
        if et == "tool_use":
            name = str(ev.get("name") or "")
            report_progress(fn, "step", legacy(name))
            step = describe(name, ev.get("input"), cwd=cwd, sid=str(ev.get("id") or ""))
            report_progress(fn, "tool", json.dumps(step, ensure_ascii=False))
        elif et == "tool_result":
            ok = not ev.get("is_error")
            report_progress(fn, "tool", json.dumps({"result_of": str(ev.get("tool_use_id") or ev.get("id") or ""),
                                                    "status": "ok" if ok else "error",
                                                    "note": result_note(ev.get("content"), ok)}, ensure_ascii=False))


def account_step(note: str) -> str:
    """换号也画成一步（「已换到 个人账号 接着做」）。只有这句话，拿不到换号前后的额度数。"""
    return json.dumps({"id": "", "verb": "account", "label": VERBS["account"], "target": _clip(note, 120),
                       "add": 0, "del": 0, "status": "ok", "note": "", "tool": ""}, ensure_ascii=False)


def parse(text: str) -> Optional[dict[str, Any]]:
    """``"tool"`` 进度的内容读回来；读不出来返回 None（调用方忽略）。"""
    try:
        d = json.loads(text)
    except (TypeError, ValueError):
        return None
    return d if isinstance(d, dict) else None
