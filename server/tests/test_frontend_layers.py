"""前端分层守卫：2026-12-08 解耦整改（ADR-0062）立下的边界，谁破坏谁红。

client/src 的分层（只许往下依赖）：

    pages/ · layouts/      页面与外壳；外壳可以挂页面（SettingsDialog、IvyeaAgentDock 就在 layouts/）
      ↓
    components/ · hooks/   通用组件，不认识任何页面
      ↓
    lib/                   工具与全局事件（例如 lib/settingsNav 的 openSettings）
    api/ · types/          接口层：页面和组件只调这里的函数，不自己拼地址

agents/ 是移植来的独立子树（自己的 React 根、自己的 api.js），只许用宿主的 lib/ 与 api/，
外加 _AGENTS_HOST_OK 里写明理由的个别组件。

新增文件时这里红了：别往白名单里加，先想想东西是不是放错了层。
"""
from __future__ import annotations

import os
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "client" / "src"

_IMPORT = re.compile(r"""(?:^|\n)\s*(?:import|export)\b[^'"]*?\bfrom\s*['"]([^'"]+)['"]|\bimport\(\s*['"]([^'"]+)['"]""")

#: 允许绕过 api 层直接 fetch 的文件，以及理由（它们故意不走 axios 实例的拦截器）
_RAW_FETCH_OK = {
    "components/ErrorBoundary.tsx": "上报前端崩溃：页面已经崩了，不能再依赖 axios 与其拦截器",
    "components/AutoFixProvider.tsx": "后端重启期间探活：401 拦截器会把人踢去登录页",
    "lib/saveBlob.ts": "下载任意地址的文件为 Blob",
    "lib/lightbox.ts": "下载 / 复制图片（含跨域图床，要 no-referrer）",
    "pages/workbench/listing/VisualStep.tsx": "下载生成好的图片原文件",
}

#: agents 子树里允许用宿主组件的地方，以及理由
_AGENTS_HOST_OK = {
    ("agents/components/project-creation-wizard/index.tsx", "components/console/FolderPicker"):
        "弹窗经 createPortal 挂在 body 上，在 agents 的 Tailwind 作用域之外，只能用宿主样式的组件",
}


def _files():
    for p in SRC.rglob("*"):
        if p.suffix in (".ts", ".tsx", ".js", ".jsx") and p.is_file():
            yield p


def _rel(p: Path) -> str:
    return p.relative_to(SRC).as_posix()


def _top(rel: str) -> str:
    return rel.split("/", 1)[0]


def _imports(p: Path):
    """(解析后的 src 相对路径（不含扩展名）, 原始写法)；只管相对导入。"""
    src = p.read_text(encoding="utf-8")
    for m in _IMPORT.finditer(src):
        spec = m.group(1) or m.group(2)
        if not spec.startswith("."):
            yield None, spec
            continue
        target = os.path.normpath(os.path.join(os.path.dirname(_rel(p)), spec)).replace(os.sep, "/")
        yield target, spec


def test_guard_sees_the_tree():
    rels = [_rel(p) for p in _files()]
    assert len(rels) > 300 and any(r.startswith("pages/") for r in rels) and any(r.startswith("agents/") for r in rels)


def test_shared_layers_never_import_pages_or_layouts():
    bad = []
    for p in _files():
        r = _rel(p)
        if _top(r) not in ("components", "hooks", "lib", "api", "types"):
            continue
        for t, spec in _imports(p):
            if t and _top(t) in ("pages", "layouts"):
                bad.append(f"{r} → {spec}")
    assert not bad, "通用层引用了页面 / 外壳（共享的东西下沉到 components / lib）：\n" + "\n".join(bad)


def test_lib_api_types_never_import_components():
    bad = []
    for p in _files():
        r = _rel(p)
        if _top(r) not in ("lib", "api", "types"):
            continue
        for t, spec in _imports(p):
            if t and _top(t) == "components":
                bad.append(f"{r} → {spec}")
    assert not bad, "lib / api / types 引用了组件（类型挪到 lib 或 types 里）：\n" + "\n".join(bad)


def test_only_the_api_layer_talks_http():
    bad = []
    for p in _files():
        r = _rel(p)
        if _top(r) in ("api", "agents"):
            continue
        src = p.read_text(encoding="utf-8")
        for t, spec in _imports(p):
            if spec == "axios":
                bad.append(f"{r}: import axios")
        if re.search(r"import\s*\{[^}]*\bapi\b[^}]*\}\s*from\s*['\"][./]*api/client['\"]", src):
            bad.append(f"{r}: 直接拿 api/client 的 axios 实例")
        if r not in _RAW_FETCH_OK:
            for i, line in enumerate(src.splitlines(), 1):
                code = line.split("//", 1)[0]
                if re.search(r"(?<![\w.])fetch\(", code):
                    bad.append(f"{r}:{i}: {line.strip()[:80]}")
    assert not bad, "页面 / 组件绕过 api 层直接发请求（在 api/ 里加函数）：\n" + "\n".join(bad)


def test_raw_fetch_allowlist_is_not_stale():
    for r in _RAW_FETCH_OK:
        p = SRC / r
        assert p.exists(), f"{r} 已经不存在，删掉这条白名单"
        assert re.search(r"(?<![\w.])fetch\(", p.read_text(encoding="utf-8")), f"{r} 已经不裸 fetch 了，删掉这条白名单"


def test_agents_subtree_uses_only_host_lib_and_api():
    bad = []
    for p in _files():
        r = _rel(p)
        if _top(r) != "agents":
            continue
        for t, spec in _imports(p):
            if not t or _top(t) in ("agents", "lib", "api"):
                continue
            if (r, t) in _AGENTS_HOST_OK:
                continue
            bad.append(f"{r} → {spec}")
    assert not bad, "agents 子树引用了宿主的组件 / 页面：\n" + "\n".join(bad)
