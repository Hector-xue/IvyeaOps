"""数据源接口变了 → 让全局智能体改解析（连接中心「数据源接口健康」里每条问题的「让智能体修」）。

只负责把**修这个问题需要知道的东西**备齐，交给 ``autofix_service``（隔离副本里改、人看过 diff
再合并、能回滚）。备齐的东西：

- 问题本身（哪个接口、哪种检查发现的、影响哪些板块）；
- 接口现在真实返回长什么样（真调一次，花这一个接口的点数；接口清单类问题改拉免费的参数说明）；
- 我们代码里哪些地方在调这个接口（行号），省得智能体满仓库找。

拼提示词是纯函数 ``build_prompt``，测试直接喂数据。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.services import source_health as _health

_APP = Path(__file__).resolve().parents[1]          # server/app
_REPO = _APP.parents[1]                               # 仓库根
_RAW_MAX = 6000
_KIND = {"contract": "每天的接口清单比对", "canary": "每周实测（用真实的词 / ASIN / 类目真调一遍，再用我们的解析函数检查）",
         "drift": "使用中发现（接口回了东西，我们却解析出空）"}


def code_refs(tool: str, root: Path = _APP, limit: int = 20) -> List[str]:
    """代码里引用这个接口名的地方：``path:line  那一行``（相对仓库根）。认三种：字符串里的接口名（调用处）、
    同名的解析函数定义和调用（``def category_trend`` / ``parse.category_trend(``）—— 改的多半就是这个函数。"""
    name = re.escape(tool)
    pat = re.compile(rf"""["']{name}["']|\bdef {name}\(|\.{name}\(""")
    out: List[str] = []
    for f in sorted(root.rglob("*.py")):
        try:
            lines = f.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        for i, line in enumerate(lines, 1):
            if pat.search(line):
                out.append(f"{f.relative_to(_REPO).as_posix()}:{i}  {line.strip()[:140]}")
                if len(out) >= limit:
                    return out
    return out


def _clip(v: Any) -> str:
    text = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    return text if len(text) <= _RAW_MAX else text[:_RAW_MAX] + f"\n…（共 {len(text)} 字，后面截掉了）"


def build_prompt(problem: Dict[str, Any], *, refs: List[str], args: Optional[Dict[str, Any]] = None,
                 raw: Any = None, raw_error: Optional[str] = None, schema: Any = None) -> str:
    tool = problem.get("tool") or ""
    parts = [
        "你是 IvyeaOps 项目（FastAPI 后端 server/ + React 前端 client/）的维护工程师。",
        "当前工作目录就是该项目的一个隔离副本，可以直接读写文件。",
        "",
        f"外部数据源 Sorftime 的接口 `{tool}` 变了，我们这边受影响，需要你改代码适配：",
        "",
        f"- 问题：{problem.get('what') or ''}",
        f"- 怎么发现的：{_KIND.get(problem.get('kind') or '', problem.get('kind') or '')}",
        f"- 影响的板块：{problem.get('where') or '（未登记）'}",
    ]
    if refs:
        parts += ["", "代码里调这个接口的地方：", *[f"  {r}" for r in refs]]
    if schema is not None:
        parts += ["", "接口现在的参数说明（tools/list 里这一项）：", "```json", _clip(schema), "```"]
    if args is not None:
        parts += ["", f"刚刚用参数 {json.dumps(args, ensure_ascii=False)} 真调了一次，原样返回如下"
                      "（注意：Sorftime 返回里的 doc 说明经常是旧的，以 data 的实际形状为准）："]
        parts += (["```", f"调用失败：{raw_error}", "```"] if raw_error else ["```json", _clip(raw), "```"])
    parts += [
        "",
        "要求：",
        "1. 先读上面列出的调用点和对应的解析函数（多在 server/app/services 下，Sorftime 的通用拆包在 "
        "sorftime_service.py 的 unwrap / rows / record），对照真实返回找出为什么解析不出来。",
        "2. 解析要**新旧两种形状都认**（别的站点 / 缓存里可能还是旧格式），只改必要的文件，不要大范围重构。",
        "3. 把上面的真实返回存成测试样本，在 server/tests 里补一条测试：新形状能解析出值、旧形状照样能解析。"
        "可以跑 `python -m pytest -q <你改的测试文件>`（在 server/ 目录下）确认通过；别跑全量测试。",
        "4. 如果是接口参数变了（改名 / 新增必填），同步改调用处传的参数，以及 server/app/services/source_health.py "
        "里 CONTRACT 登记表这个接口的 params。",
        "5. **禁止**启动服务、执行 systemctl / 重启、安装依赖、调用任何外部接口。只改代码和测试。",
        "6. 如果从返回看不是我们解析的问题（比如接口本身报错、Key 没权限、这个类目确实没数据），不要乱改，直接说明判断。",
        "7. 完成后用中文简要输出：接口怎么变的、你改了哪些文件、为什么这样改。",
        "",
        "现在开始。",
    ]
    return "\n".join(parts)


def find_problem(key: str, source: str = "sorftime") -> Dict[str, Any]:
    for p in _health.status(source)["problems"]:
        if p.get("key") == key:
            return p
    raise LookupError("这条问题已经不在了（可能已恢复），刷新看看")


async def start(key: str, source: str = "sorftime") -> Dict[str, Any]:
    """备齐上下文，起一个修复任务（返回 autofix 的任务，前端接着轮询 / 审核）。"""
    from app.services import autofix_service, source_canary
    problem = find_problem(key, source)
    tool = problem.get("tool") or ""
    ctx: Dict[str, Any] = {"refs": code_refs(tool)}
    if problem.get("kind") == "contract":
        tools = await source_canary._tools_list(source)
        ctx["schema"] = next((t.get("inputSchema") for t in tools if t.get("name") == tool), "（接口清单里已经没有它了）")
    elif tool in source_canary.check_tools():
        got = await source_canary.sample(source, tool)
        ctx.update(args=got["args"], raw=got["raw"], raw_error=got["error"])
    error = {"feature": f"{_health.LABEL.get(source, source)} 接口 {tool}", "endpoint": f"{source}:{tool}",
             "method": "", "status": None, "detail": problem.get("what") or ""}
    return await autofix_service.start_diagnose(error, prompt=build_prompt(problem, **ctx))
