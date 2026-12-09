"""广告审计导出（services/ad_audit_export）：格式校验、缺任务、缺产物的错误要和以前一样回给前端。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.errors import ServiceError
from app.services import ad_audit_export


def test_unknown_format_is_400():
    with pytest.raises(ServiceError) as e:
        ad_audit_export.export_file("nope", "docx")
    assert e.value.status_code == 400


@pytest.mark.parametrize("fmt", ["deliverable", "brief", "pptx"])
def test_missing_job_is_404(fmt):
    with pytest.raises(ServiceError) as e:
        ad_audit_export.export_file("no-such-job-xyz", fmt)
    assert e.value.status_code == 404 and e.value.detail == "没有这个任务"


def test_missing_artifact_explains_why():
    with pytest.raises(ServiceError) as e:
        ad_audit_export.export_file("no-such-job-xyz", "xlsx")
    assert e.value.status_code == 404 and "report.json" in e.value.detail
    with pytest.raises(ServiceError) as e:
        ad_audit_export.export_file("no-such-job-xyz", "pdf")
    assert e.value.status_code == 404 and "HTML" in e.value.detail


def test_route_returns_the_same_error_body():
    from app import main
    # 覆盖路由**实际挂着的**那个鉴权函数：别的测试可能重载过 app.core.security，
    # 那之后 security.require_user 已是新对象，按它覆盖不生效（全量跑时表现为 401）
    route = next(r for r in main.app.routes if getattr(r, "path", "") == "/api/ad-audit/{job_id}/download")
    auth = next(d.call for d in route.dependant.dependencies if d.call.__name__ == "require_user")
    main.app.dependency_overrides[auth] = lambda: "tester"
    try:
        with TestClient(main.app) as c:
            r = c.get("/api/ad-audit/no-such-job-xyz/download", params={"fmt": "docx"})
            # main 给 ServiceError 和 HTTPException 包同一种响应体（detail + error 信封）
            assert r.status_code == 400
            assert r.json()["detail"] == "fmt must be md, json, xlsx, html, deliverable, brief, pptx or pdf"
            assert r.json()["error"]["code"] == "BAD_REQUEST"
            r = c.get("/api/ad-audit/no-such-job-xyz/download", params={"fmt": "brief"})
            assert r.status_code == 404 and r.json()["detail"] == "没有这个任务"
    finally:
        main.app.dependency_overrides.pop(auth, None)
