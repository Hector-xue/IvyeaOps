"""给智能体桥接和老接口用：同步跑完一份新引擎报告，返回老 generate_report 的字段形状。"""
from __future__ import annotations

import time
from typing import Any, Dict

from app.services.insight import fetch, jobs, kinds


def available() -> bool:
    return fetch.configured()


async def run(kind: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """建任务并等它跑完。失败抛 RuntimeError（带任务里记下的原因），参数不对抛 ValueError。"""
    kinds.load()
    start = time.time()
    meta = jobs.create(kind, params)
    job = await jobs.wait(meta["id"]) or {}
    if job.get("status") != "done":
        raise RuntimeError(job.get("error") or f"报告没生成（状态 {job.get('status')}）")
    result = job.get("result") or {}
    return {"id": job["id"], "job": job, "result": result, "report": job.get("report_md") or "",
            "provider": (result.get("ai") or {}).get("provider") or "（AI 未参与）",
            "warnings": result.get("warnings") or [], "elapsed_s": round(time.time() - start, 1)}
