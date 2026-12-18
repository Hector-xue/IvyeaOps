"""AI 解读：只拿程序算好的事实包写解读，主脑不在线 / 超时时报告照样成立。"""
from __future__ import annotations

import asyncio
import contextvars
import json
import re
from typing import Any, Dict, Optional, Tuple

from app.core import json_lenient

AI_TIMEOUT_S = 300.0

RULES = (
    "规则：只引用下面给出的数字，没有的数不要编；不要承诺销量或利润；"
    "结论必须与给定的程序结论一致，不许改判；不要写「好的」「我先」之类的过程话，直接写正文；"
    "列表用 1. 2. 3. 或 -，不要用 [ ] 勾选框。"
)


# 这份报告用户选的智能体（jobs._run 在任务协程里设一次）。各报告里的 AI 调用不用逐个传 agent，
# 显式传了 agent 的以显式的为准。"" = 跟随全局。
job_agent: contextvars.ContextVar[str] = contextvars.ContextVar("insight_job_agent", default="")


async def _generate(prompt: str, agent: str) -> Tuple[str, str]:
    """agent 为空 = 跟随全局智能体；给了 = 指定那一家（用不了就报错，不换别家顶替 —— 用户选它是有理由的）。"""
    from app.services import ai_synthesis_service as ai
    agent = agent or job_agent.get()
    if agent:
        return agent, await ai.generate_text_provider(agent, prompt)
    return await ai.run_text_chain(prompt, agent_retrieval=False)


generate = _generate     # 报告引擎以外（选品）也走这一个入口：同样的「跟随全局 / 指定一家」语义


async def interpret(task: str, structure: str, facts: Dict[str, Any], *, limit: int = 900,
                    agent: str = "") -> Dict[str, Any]:
    """task：你是谁、要写给谁；structure：固定的小标题结构。返回 {text, provider, error}。"""
    prompt = (f"{task}\n请用中文 Markdown 写，结构固定为：\n{structure}\n{RULES}总长不超过 {limit} 字。\n\n"
              f"事实（JSON，数字由程序从数据源取得并计算）：\n{json.dumps(facts, ensure_ascii=False, indent=1, default=str)}")
    try:
        provider, text = await asyncio.wait_for(_generate(prompt, agent), AI_TIMEOUT_S)
        return {"text": _clean(text), "provider": provider, "error": None}
    except asyncio.TimeoutError:
        return {"text": "", "provider": None, "error": f"AI 超过 {int(AI_TIMEOUT_S)} 秒没写完，数据部分不受影响"}
    except Exception as exc:  # noqa: BLE001 — 主脑不在线时报告照样成立
        return {"text": "", "provider": None, "error": str(exc)[:300] or type(exc).__name__}


async def preflight(agent: str = "", timeout: float = 120.0) -> Optional[str]:
    """先问一句最小的话，确认这份报告要用的 AI 现在答得上来。答不上返回原因，答得上返回 None。

    给「没有 AI 就不成立」的报告（产品定义）在**扣数据源点数之前**用：2026-12-17 实跑两次都是先扣了 38 点，
    才发现全局智能体余额不足（402）/ Codex 额度用完。花一句话的 token，换不白扣点。"""
    res = await structured("连通检查。", '{"ok": true}', {"q": "回 ok"}, agent=agent, timeout=timeout)
    return None if res.get("data") is not None else (res.get("error") or "AI 没回")


async def structured(task: str, schema_hint: str, payload: Dict[str, Any], *, agent: str = "",
                     timeout: float = AI_TIMEOUT_S) -> Dict[str, Any]:
    """要 AI 回一段 JSON（评论打标签、Listing 改写、产品画像）。返回 {data, provider, error}；解析不了算失败。"""
    prompt = (f"{task}\n只输出一个 JSON，不要任何解释、不要代码块标记。格式：\n{schema_hint}\n\n"
              f"输入：\n{json.dumps(payload, ensure_ascii=False, default=str)}")
    try:
        provider, text = await asyncio.wait_for(_generate(prompt, agent), timeout)
    except asyncio.TimeoutError:
        return {"data": None, "provider": None, "error": f"AI 超过 {int(timeout)} 秒没回"}
    except Exception as exc:  # noqa: BLE001
        return {"data": None, "provider": None, "error": str(exc)[:300] or type(exc).__name__}
    data = parse_json(text)
    if data is None:
        return {"data": None, "provider": provider, "error": "AI 回的不是可解析的 JSON：" + text.strip()[:120]}
    return {"data": data, "provider": provider, "error": None}


def parse_json(text: str) -> Optional[Any]:
    """从 AI 回答里抠出 JSON：容忍 ```json 代码块和前后多余的字。"""
    if not text:
        return None
    s = text.strip()
    m = re.search(r"```(?:json)?\s*(.+?)```", s, re.S)
    if m:
        s = m.group(1).strip()
    for opener, closer in (("{", "}"), ("[", "]")):
        a, b = s.find(opener), s.rfind(closer)
        if a != -1 and b > a:
            got = json_lenient.loads(s[a:b + 1])      # 修一次常见毛病（中文里的 ASCII 引号、末尾逗号）
            if got is not None:
                return got
    return None


_PREAMBLE = re.compile(r"^\s*(好的|好|明白|收到|我(先|来|会|将))[^\n]{0,60}\n+", re.S)


def _clean(text: str) -> str:
    """去掉开头的过程话（「好的，我先…」），去掉包在外面的 ```markdown 代码块。"""
    s = (text or "").strip()
    m = re.fullmatch(r"```(?:markdown|md)?\s*(.+?)```", s, re.S)
    if m:
        s = m.group(1).strip()
    for _ in range(2):
        s = _PREAMBLE.sub("", s, count=1)
    return s.strip()
