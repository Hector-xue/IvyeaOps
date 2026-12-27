"""Map history failures to explicit HTTP responses without leaking database paths."""
from __future__ import annotations

from fastapi import HTTPException
from app.services.report_history import HistoryConflict, HistoryUnavailable


def history_call(action, *args, **kwargs):
    try:
        return action(*args, **kwargs)
    except HistoryConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except HistoryUnavailable as exc:
        raise HTTPException(503, "无法访问历史库，请检查磁盘和数据库状态后重试") from exc
    except (ValueError, OverflowError) as exc:
        raise HTTPException(422, "报告数据源或字段无效") from exc


def delete_version(request):
    if request is None:  # in-process maintenance
        return None
    value = request.headers.get("X-Ops-History")
    if not value and "X-Ops-Context" in request.headers:
        raise HTTPException(409, "删除需要历史版本，请刷新核对")
    return value or ""
