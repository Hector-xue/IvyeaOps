"""只在已知工具协议边界读取回执。业务数据和模型生成的正文不参与权限或状态判定。"""
from __future__ import annotations

import asyncio
import re
from typing import Any

from app.core.redact import redact

HINTS = {
    "not_found": "未找到指定目标，请核对名称或编号",
    "bad_arguments": "参数无效，请检查输入",
    "permission_denied": "无权操作，请核对授权",
    "rate_limited": "已达到调用限制，请稍后再查",
    "timeout": "等待超时，请先核对回执",
    "unavailable": "服务暂不可用，请检查连接",
    "unknown": "结果未确认，请先核对回执或历史，不要重复提交",
    "partial": "只有部分结果，请核对缺项，不要自动重发",
    "cancelled": "已取消，已提交的操作需核对回执",
    "submitted": "请求已提交，请查询原任务，不要重复提交",
    "pending": "仍在处理，请稍后查询原任务",
    "failed": "执行失败，请核对原因",
}


def safe_detail(value: Any, limit: int = 500) -> Any:
    if isinstance(value, (dict, list)):
        obj = redact(value)
        if isinstance(obj, list):
            return [safe_detail(v) for v in obj]
        return {k: safe_detail(v) for k, v in obj.items()}
    if not isinstance(value, str):
        return value
    # 异常可含上游 URL、认证头和请求参数。命中时整段移除。
    if re.search(r"(?i)https?://|bearer\s|(?:token|auth\w*|cookie|api[_-]?key|secret|password|signature)[\"']?\s*[:=]", value):
        prefix = value.partition(":")[0]
        return (prefix + ": " if re.fullmatch(r"[a-zA-Z0-9_.-]{1,50}", prefix) else "") + "上游错误详情已隐藏"
    return redact(value)[:limit]


def exception_code(exc: Exception, *, write: bool = False) -> str:
    from app.services import ivyea_agent_service as ia
    cause = exc.__cause__ or exc
    status = getattr(cause, "code", None) or getattr(exc, "status_code", None)
    code = {400: "bad_arguments", 401: "permission_denied", 403: "permission_denied",
            404: "not_found", 422: "bad_arguments", 429: "rate_limited"}.get(status)
    if code:
        return code
    if isinstance(exc, (FileNotFoundError, LookupError, ia.IvyeaAgentNotFound)):
        return "not_found"
    if isinstance(exc, PermissionError):
        return "permission_denied"
    if write:
        return "unknown"
    if isinstance(getattr(cause, "reason", cause), (TimeoutError, asyncio.TimeoutError)) or status in (408, 504):
        return "timeout"
    if isinstance(exc, ValueError):
        return "bad_arguments"
    if isinstance(exc, (ia.IvyeaAgentUnavailable, OSError)) or status in (502, 503):
        return "unavailable"
    return "failed"


def ops_state(name: str, value: Any) -> str:
    """识别动作的回执。列表里的历史任务、健康检查子项和质量字段不能代表本次执行。"""
    if not isinstance(value, dict):
        return ""
    status = value.get("status")
    if name in ("lingxing.confirm_ticket", "lingxing.rollback_ticket", "lingxing_operate"):
        if name == "lingxing.confirm_ticket" and status == "awaiting_human" and isinstance(value.get("result"), dict) and value["result"].get("dry_run") is True:
            return ""
        if status in ("uncertain", "executing", "reverting"):
            return "unknown"
        if status in ("reviewing", "awaiting_human", "desktop_pending") and not value.get("error"):
            return "submitted"
        if value.get("error") and status in ("executed", "rolled_back"):
            return "partial"
        if value.get("error") or status in ("failed", "guardrail_blocked", "review_rejected"):
            return "failed"
    if name == "lingxing.batch_decide":
        rows = value.get("results") or []
        if value.get("done") != value.get("total") or any(not r.get("ok") for r in rows):
            return "partial" if value.get("done") else "unknown"
        if any(r.get("status") == "desktop_pending" for r in rows):
            return "submitted"
    if value.get("ok") is False or value.get("isError") is True:
        return "failed"
    if name == "home_pulse" and isinstance(value.get("current"), dict) and value["current"].get("error"):
        return "failed"
    if name in ("home.keyword_pulse", "market.pulse") and (value.get("detail_error") or value.get("trend_error")):
        delivered = any(not value.get(k + "_error") and value.get(k) is not None for k in ("detail", "trend"))
        return "partial" if delivered else "failed"
    if name == "home.keyword_extends_refresh" and value.get("error") and value["error"] != "无拓展词":
        return "failed"
    if name == "home.category" and value.get("error"):
        return "failed"
    if name == "home.market_daily_backfill" and (value.get("error") or value.get("warnings")):
        return "partial" if value.get("filled") or value.get("asin_daily") else "failed"
    if name == "home.market_backfill" and (value.get("sv_error") or value.get("sales_error") or value.get("asin_errors")):
        if value.get("market_points") or value.get("asin_points"):
            return "partial"
        # asin_errors 也统计空序列，没有明确上游错误时不能声称失败。
        return "failed" if value.get("sv_error") or value.get("sales_error") else "unknown"
    if name == "market_collect_data" and value.get("warnings"):
        return "partial" if value.get("data") else "failed"
    if value.get("errors") and (name == "lingxing.create_tickets" or "text" in value or "result" in value):
        return "partial" if value.get("created") or value.get("text") or value.get("result") else "failed"
    if name == "image_translate.translate":
        rows = value.get("results")
        if not isinstance(rows, list) or not rows:
            return "unknown"
        saved = sum(bool(isinstance(r, dict) and r.get("id") and r.get("url") and not r.get("error")) for r in rows)
        if saved != len(rows):
            if saved:
                return "partial"
            return "failed" if all(isinstance(r, dict) and r.get("error") for r in rows) else "unknown"
    if name == "image_generate":
        return "submitted" if value.get("task_id") else "unknown"
    if name in ("ad_audit_start", "asin_audit_start") and value.get("job_id") and not status:
        return "submitted"
    if name in ("image_status", "keyword_strategy", "launch_check", "lingxing_optimizer",
                "ad_audit_status", "asin_audit_status", "ad_audit_start", "asin_audit_start"):
        if status in ("cancelled", "canceled", "stopped"):
            return "cancelled"
        if status in ("unknown", "uncertain"):
            return "unknown"
        if status in ("failed", "error") or value.get("error"):
            return "partial" if value.get("images") else "failed"
        if status == "partial":
            return "partial"
        if status in ("running", "queued", "processing", "pending", "uploaded", "in_progress", "submitted", "waiting", "claimed"):
            return "pending"
        if name in ("launch_check", "keyword_strategy") and status != "done":
            return "unknown"
        if name == "image_status" and (status != "completed" or not value.get("images")):
            return "unknown"
    return ""


def clean_errors(value: Any) -> Any:
    """保留业务值及失败范围。只对报错字段做遮蔽，尤其不能改写正常报表里的关键词。"""
    if isinstance(value, dict):
        return {k: safe_detail(v) if k in ("error", "errors", "warnings", "message", "detail",
                                                      "detail_error", "trend_error", "sv_error", "sales_error")
                else clean_errors(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clean_errors(v) for v in value]
    return value
