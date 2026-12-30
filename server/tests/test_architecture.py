"""分层守卫：2026-12-08 解耦整改（ADR-0062）立下的边界，谁破坏谁红。

三层，只许往下依赖：

    路由层  app.routers.* / app.agents.routers.* / app.agents.router / app.agents.ws / app.main
      ↓      只解析参数、包响应（SSE / 文件 / HTML / WebSocket 这些传输层的事）
    业务层  app.services.* / app.agents.*（除上面那几个）
      ↓      不认识 HTTP：失败抛 core.errors.ServiceError / ContractError
    底座    app.core.*

守的是：
1. core 不依赖业务层、路由层（含函数内的延迟导入 —— 延迟导入也是依赖）；
2. 业务层不依赖路由层；
3. 只有路由层能 import fastapi / starlette（两个有理由的例外列在 _FASTAPI_OK）；
4. 路由层不碰数据库（不 import sqlite3、不写 SQL）；
5. 路由层以外没有循环依赖（以前有 8 组，整改清零）。

新增模块时如果这里红了：别往白名单里加，先想想逻辑是不是放错了层。
"""
from __future__ import annotations

import ast
import re
from collections import defaultdict
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"

#: 路由层（传输层）的模块
_ROUTER_LAYER = re.compile(r"^app\.(routers(\..+)?|agents\.routers(\..+)?|agents\.router|agents\.ws|main)$")

#: 允许 import fastapi 的非路由模块，以及理由
_FASTAPI_OK = {
    "app.core.security": "鉴权依赖（require_user / require_admin …）本身就是 FastAPI 依赖项",
    "app.services.capabilities.registry": "能力清单是从 FastAPI 路由表生成的，它的职责就是读路由表",
}


def _modname(p: Path) -> str:
    parts = list(p.relative_to(APP.parent).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _modules() -> dict[str, Path]:
    return {_modname(p): p for p in APP.rglob("*.py") if "tests" not in p.relative_to(APP).parts}


_MODS = _modules()


def _resolve(cur: str, is_pkg: bool, node: ast.ImportFrom) -> list[str]:
    if node.level:
        base = cur.split(".") if is_pkg else cur.split(".")[:-1]
        base = base[: len(base) - (node.level - 1)]
        mod = ".".join(base + ([node.module] if node.module else []))
    else:
        mod = node.module or ""
    return [f"{mod}.{a.name}" if f"{mod}.{a.name}" in _MODS else mod for a in node.names]


def _imports() -> dict[str, list[tuple[str, int]]]:
    """模块 → [(被导入的 app 模块 / 第三方顶层名, 行号)]，含函数内导入，不含 TYPE_CHECKING 块。"""
    out: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for m, p in _MODS.items():
        tree = ast.parse(p.read_text(encoding="utf-8"))
        skip: set[int] = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.If) and "TYPE_CHECKING" in ast.unparse(n.test):
                skip.update(id(x) for x in ast.walk(n))
        for n in ast.walk(tree):
            if id(n) in skip:
                continue
            if isinstance(n, ast.Import):
                targets = [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom):
                targets = _resolve(m, p.name == "__init__.py", n)
            else:
                continue
            for t in targets:
                if t.startswith("app"):
                    while t and t not in _MODS:
                        t = t.rsplit(".", 1)[0] if "." in t else ""
                if t and t != m:
                    out[m].append((t, n.lineno))
    return out


_IMPORTS = _imports()


def _layer(m: str) -> str:
    if _ROUTER_LAYER.match(m):
        return "router"
    if m.startswith("app.core"):
        return "core"
    if m.startswith("app."):
        return "service"
    return "external"


def test_core_depends_on_nothing_above_it():
    bad = [f"{m}:{ln} → {t}" for m, ts in _IMPORTS.items() if _layer(m) == "core"
           for t, ln in ts if _layer(t) in ("service", "router")]
    assert not bad, "core 反向依赖了上层（改成由上层登记钩子，见 core.jobs.add_terminal_listener）：\n" + "\n".join(bad)


def test_services_never_import_routers():
    bad = [f"{m}:{ln} → {t}" for m, ts in _IMPORTS.items() if _layer(m) == "service"
           for t, ln in ts if _layer(t) == "router"]
    assert not bad, "业务层依赖了路由层：\n" + "\n".join(bad)


def test_only_the_router_layer_knows_http():
    bad = [f"{m}:{ln} → {t}" for m, ts in _IMPORTS.items()
           if _layer(m) in ("service", "core") and m not in _FASTAPI_OK
           for t, ln in ts if t.split(".")[0] in ("fastapi", "starlette")]
    assert not bad, ("业务层 / 底座 import 了 fastapi —— 失败请抛 core.errors.ServiceError"
                     "（固定错误格式的移植接口用 ContractError）：\n" + "\n".join(bad))


def test_fastapi_allowlist_is_not_stale():
    for m in _FASTAPI_OK:
        assert m in _MODS, f"白名单里的 {m} 已经不存在，删掉这一条"
        assert any(t.split(".")[0] in ("fastapi", "starlette") for t, _ in _IMPORTS[m]), \
            f"{m} 已经不 import fastapi 了，把它从白名单里删掉"


_SQL = re.compile(r"\bCREATE\s+TABLE\b|\.execute\(|\.executemany\(|\.executescript\(", re.I)


def test_routers_do_not_touch_the_database():
    bad = []
    for m, p in _MODS.items():
        if _layer(m) != "router":
            continue
        src = p.read_text(encoding="utf-8")
        if any(t == "sqlite3" for t, _ in _IMPORTS[m]):
            bad.append(f"{m}: import sqlite3")
        for i, line in enumerate(src.splitlines(), 1):
            code = line.split("#", 1)[0]
            if _SQL.search(code):
                bad.append(f"{m}:{i}: {line.strip()[:80]}")
    assert not bad, "路由层直接读写数据库（建表 / SQL 放进 services 的数据层）：\n" + "\n".join(bad)


def _cycles() -> list[list[str]]:
    graph = {m: {t for t, _ in ts if t in _MODS and _layer(t) != "router"}
             for m, ts in _IMPORTS.items() if _layer(m) != "router"}
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on: set[str] = set()
    out: list[list[str]] = []
    counter = [0]

    def strong(v: str) -> None:          # Tarjan，迭代深度在这个规模下够用
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in graph.get(v, ()):
            if w not in index:
                strong(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                out.append(sorted(comp))

    import sys
    old = sys.getrecursionlimit()
    sys.setrecursionlimit(max(old, 10000))
    try:
        for v in list(graph):
            if v not in index:
                strong(v)
    finally:
        sys.setrecursionlimit(old)
    return out


def test_no_import_cycles_below_the_router_layer():
    cycles = _cycles()
    assert not cycles, ("业务层 / 底座出现循环依赖（含函数内延迟导入）。拆法参考 ADR-0062："
                        "把双方共用的那一块抽成更低的模块，或让底层只发事件、上层登记监听：\n"
                        + "\n".join(" ↔ ".join(c) for c in cycles))


def test_guard_actually_sees_the_codebase():
    """守卫自己别空转：模块数、各层都得有东西。（各条规则能否抓到违规，2026-12-08 已植入违规实测过一次。）"""
    layers = defaultdict(int)
    for m in _MODS:
        layers[_layer(m)] += 1
    assert len(_MODS) > 200 and layers["router"] > 30 and layers["service"] > 100 and layers["core"] > 15
    assert "app.services.agent_console" in _IMPORTS and _IMPORTS["app.routers.ivyea_agent"]


# ── 智能体可插拔边界（2026-12-09 解耦复查，ADR-0064）────────────────────────
#
# 全局智能体是可插拔的（agent_backends：协议 + 注册表 + 每家一个适配器）。调用方只认**能力**
# （capabilities() 上的旗子、SharedConfigurable / KnowledgeHome / VisionChain 这些可选协议），
# 不认**是哪一家**。以前「全局是不是 ivyea」散在知识库、连接中心、对话桥、审计里，换一家就有
# 地方悄悄不对（知识库新上传的进不了索引就是这么来的）。

_AGENT_LITERAL = r"[\"'](?:ivyea|ivyea-agent|claude|codex|hermes|antigravity|agy|grok|dsh)[\"']"
_ID_BRANCH = re.compile(
    rf"(?:current_id\(\)|\.id|agent_id|agent|provider|runner)\s*(?:==|!=)\s*{_AGENT_LITERAL}"
    rf"|registry\.get\(\s*{_AGENT_LITERAL}"
    r"|current_id\(\)\s+(?:not\s+)?in\s")

#: 允许按名字分叉的地方，以及理由
_ID_BRANCH_OK = {
    "app/services/agent_backends/": "适配器本身：每家的差异就该写在这里",
    "app/agents/": "CloudCLI 原生移植的会话驱动：按 provider 分派到各家会话格式的读写器（另一套体系，见 ADR-0032）",
}


def _py_files_outside(allow: dict[str, str]):
    root = APP.parent
    for p in sorted(APP.rglob("*.py")):
        rel = p.relative_to(root).as_posix()
        if "/tests/" in rel or any(rel.startswith(k) for k in allow):
            continue
        yield rel, p


def test_callers_never_branch_on_which_agent_it_is():
    bad = []
    for rel, p in _py_files_outside(_ID_BRANCH_OK):
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            if _ID_BRANCH.search(code):
                bad.append(f"{rel}:{i}: {line.strip()}")
    assert not bad, ("按智能体名字分叉了 —— 改成问能力（capabilities() / 可选协议），差异写进适配器：\n"
                     + "\n".join(bad))


#: agent_backends 往外只许依赖底座，以及下面这几个（理由）
_BACKENDS_DEPS_OK = {
    ("app.services.agent_backends.ivyea", "app.services.ivyea_agent_service"): "IvyeaAgent 适配器包的就是它自己的服务客户端",
    ("app.services.agent_backends.ivyea_cli", "app.services.ivyea_agent_service"): "同上（命令行路径）",
    ("app.services.agent_backends.ivyea_knowledge", "app.services.ivyea_agent_service"): "同上（知识库）",
    ("app.services.agent_backends.vision_slot", "app.services.model_endpoints"): "只读服务商地址常量表",
}


def test_agent_backends_do_not_depend_upwards():
    """适配器不许回头 import 业务层（共享层、审计、设置中心……）：要 ops 的东西走 ops_port，
    由组装根（app.main）注入。以前 shared_layer.connect ↔ 适配器互相 import，就是这么绕成环的。"""
    bad = []
    for m, targets in _IMPORTS.items():
        if not m.startswith("app.services.agent_backends"):
            continue
        for t, line in targets:
            if (t.startswith("app.") and not t.startswith(("app.core", "app.services.agent_backends"))
                    and (m, t) not in _BACKENDS_DEPS_OK):
                bad.append(f"{m}:{line} → {t}")
    assert not bad, "适配器往上依赖了（要什么走 ops_port）：\n" + "\n".join(bad)


def test_backends_allowlist_is_not_stale():
    for m, t in _BACKENDS_DEPS_OK:
        assert any(x == t for x, _ in _IMPORTS.get(m, [])), f"白名单过期：{m} 已经不 import {t} 了，删掉这条"


def test_agent_neutral_modules_name_no_agent():
    """这几个模块整个都不该出现任何一家的名字：它们只经协议干活。"""
    neutral = ["app/services/shared_layer/connect.py", "app/services/audit_runner.py",
               "app/services/global_agent.py", "app/services/console_bridge/turns.py",
               "app/services/connections.py"]
    # brain_front 不在这里：知识库本身永远住在 IvyeaAgent 里（和全局选谁无关），它回的数据来源标签
    # 就是 ivyea-agent；它只是不许按「全局是谁」分叉 —— 那条由上面的检查管。
    lit = re.compile(_AGENT_LITERAL)
    bad = []
    for rel in neutral:
        for i, line in enumerate((APP.parent / rel).read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            if lit.search(code) and '"""' not in line:
                bad.append(f"{rel}:{i}: {line.strip()}")
    assert not bad, "智能体中立的模块里出现了某一家的名字：\n" + "\n".join(bad)


def test_id_branch_guard_bites():
    """守卫自己的正则得真能抓到老写法（抓不到等于没守）。"""
    for code in ('if registry.current_id() == "ivyea":', "if agent_id != 'claude':", "if agent_id == 'dsh':",
                 'b = registry.get("hermes")', 'if registry.current_id() in ("codex", "claude"):'):
        assert _ID_BRANCH.search(code), code
    for code in ('if caps.native_knowledge:', 'registry.get(det.id)', 'x = "ivyea-agent"'):
        assert not _ID_BRANCH.search(code), code
