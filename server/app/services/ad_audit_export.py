"""广告审计的导出：按格式找到 / 生成文件，返回 (路径, MIME, 下载文件名)。路由只负责包成 FileResponse。

deliverable / brief / pptx 走统一的结论契约（core/findings），跟报表里那份原始 xlsx 是两个东西：
**这份是给别人看的** —— 结论一页、证据一页（指标 / 数值 / 时间窗 / 来源）、说明一页。
别人质疑「你凭什么这么说」时翻第二页。
"""
from __future__ import annotations

from pathlib import Path

from app.core.errors import ServiceError
from app.services import ad_audit

FORMATS = ("md", "json", "xlsx", "html", "deliverable", "brief", "pptx", "pdf")

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_MEDIA = {"md": "text/markdown", "json": "application/json", "xlsx": _XLSX, "html": "text/html; charset=utf-8"}


def _job_or_404(job_id: str) -> dict:
    job = ad_audit.get_job(job_id)
    if not job:
        raise ServiceError(404, "没有这个任务")
    return job


def export_file(job_id: str, fmt: str = "md") -> tuple[Path, str, str]:
    if fmt not in FORMATS:
        raise ServiceError(400, "fmt must be md, json, xlsx, html, deliverable, brief, pptx or pdf")

    if fmt in ("deliverable", "brief"):
        job = _job_or_404(job_id)
        findings = job.get("findings") or {}
        meta = {"job_id": job_id, "kind": "广告审计"}
        from app.services import deliverable
        if fmt == "brief":
            text = deliverable.build_markdown(findings, meta)
            out = ad_audit._job_dir(job_id) / "brief.md"
            out.write_text(text, encoding="utf-8")
            return out, "text/markdown", f"ad-audit-{job_id}-结论.md"
        out = deliverable.build_xlsx(ad_audit._job_dir(job_id) / "deliverable.xlsx", findings, meta)
        return Path(out), _XLSX, f"ad-audit-{job_id}-交付物.xlsx"

    if fmt == "pptx":
        job = _job_or_404(job_id)
        from app.services import deliverable
        out = deliverable.build_pptx(ad_audit._job_dir(job_id) / "deliverable.pptx",
                                     job.get("findings") or {},
                                     {"job_id": job_id, "kind": "广告审计"})
        return (Path(out), "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                f"ad-audit-{job_id}-周报.pptx")

    if fmt == "pdf":
        # PDF 走 headless chrome，把已有的 HTML 报告打印一份。**没有 chrome 不是错误**，是这台机器上没装 ——
        # 要告诉用户能怎么办，而不是回一个 500。
        html_path = ad_audit.download_path(job_id, "html")
        if html_path is None:
            raise ServiceError(404, "还没有 HTML 报告（请等任务跑完再导出 PDF）")
        from app.services import deliverable
        try:
            out = deliverable.build_pdf(ad_audit._job_dir(job_id) / "report.pdf",
                                        Path(html_path).read_text(encoding="utf-8"))
        except RuntimeError as exc:
            raise ServiceError(
                501,
                f"{exc}。你可以下载 HTML 报告，在浏览器里 Ctrl+P 另存为 PDF —— "
                f"效果一样，而且不用为这一个格式在服务器上装 Chrome。") from exc
        return Path(out), "application/pdf", f"ad-audit-{job_id}.pdf"

    path = ad_audit.download_path(job_id, fmt)
    if path is None:
        if fmt in ("xlsx", "html"):
            raise ServiceError(404, f"artifact not available ({fmt} 需要 report.json；请等任务跑完再下载)")
        raise ServiceError(404, "artifact not available")
    return Path(path), _MEDIA[fmt], f"ad-audit-{job_id}.{fmt}"
