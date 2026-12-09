"""业务层异常：服务层表达「这个请求不成立」用它，不用 FastAPI 的 HTTPException。

**为什么要有它。** 以前不少业务逻辑写在路由里，用 ``HTTPException(400, ...)`` 表达
「参数不对 / 先做某一步」。逻辑下沉到 services 之后，服务层如果继续 import fastapi，
就等于还绑在 HTTP 框架上：Agent 工具、自动化、定时任务这些**不走 HTTP** 的调用方
也得去认一个 HTTP 异常。

``ServiceError`` 只带两样东西：一个状态码（沿用 HTTP 的语义，因为它最终多半会
变成一个 HTTP 响应，借用现成的词汇比再发明一套好懂）和一句给用户看的话。

谁把它翻成什么：
- HTTP：``app.main`` 注册的处理器，响应体与 HTTPException **完全一致**
  （``{"detail": ..., "error": {...}}``），前端无感。
- Agent 工具：``services.ivyea_ops_tools._execute`` 翻成
  ``{"ok": False, "error": "http_error", "status_code": ..., "detail": ...}``，
  与以前捕获 HTTPException 时的输出一致。
"""
from __future__ import annotations

import http


class ServiceError(Exception):
    def __init__(self, status_code: int, detail: str | None = None) -> None:
        # 不给 detail 时与 HTTPException 一样取标准短语（404 → "Not Found"）
        if detail is None:
            try:
                detail = http.HTTPStatus(int(status_code)).phrase
            except ValueError:
                detail = ""
        super().__init__(detail)
        self.status_code = int(status_code)
        self.detail = detail

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"ServiceError({self.status_code}, {self.detail!r})"


class ContractError(Exception):
    """响应体**原样**给出的业务异常：给移植过来、错误格式已经定死的接口用。

    比如 agents/git 照搬 claudecodeui 的 Node 接口，失败时回 ``{"error": ..., "details": ...}``，
    前端按这个形状读；套用 ServiceError 的 ``{"detail": ...}`` 会把它读空。服务层抛它，
    ``app.main`` 的处理器回 ``JSONResponse(status_code, body)``，服务层不用 import fastapi。
    """

    def __init__(self, status_code: int, body: dict) -> None:
        super().__init__(str(body.get("error") or body))
        self.status_code = int(status_code)
        self.body = dict(body)
