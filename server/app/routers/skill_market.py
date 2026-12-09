"""能力市场接口：浏览门道的 Skill，看清能力清单后再安装。

**这里的每个出站请求都由用户的动作触发**，没有任何后台轮询、没有心跳、不带机器
标识。市场默认关闭；关着的时候这些端点直接回 403 并说明原因，而不是偷偷去连。

安装的顺序是刻意的：``preview`` 先把包拉下来、校验、静态分析，把能力清单交给
用户；``install`` 必须带上用户确认过的那份指纹。**没看过清单就装不了** ——
"我不知道它要干什么就点了安装"这件事不该发生。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from app.core.security import require_admin
from app.services import skill_market as sm
from app.services.skill_market_remote import (
    _require_enabled,
    _fetch_package,
    _allow_class_b,
    PreviewBody,
    InstallBody,
    UninstallBody,
)


from app.services import skill_market_remote as _svc

router = APIRouter()


@router.get("/status")
def market_status(_admin: str = Depends(require_admin)) -> dict:
    """给前端判断该显示什么：关着、开着、还是开着但连不上。"""
    return {
        "enabled": sm.market_enabled(),
        "url": sm.market_url(),
        "installed": sm.installed(),
        # 前端据此决定 B 类是显示「安装」还是「需手动安装」。
        "allow_class_b": _allow_class_b(),
    }


@router.get("/skills/{slug:path}/detail")
def detail(slug: str, _admin: str = Depends(require_admin)) -> dict:
    """转发门道的详情。**只转发不缓存** —— 缓存一份别人的目录，
    迟早会显示已经下架或已修订的内容。"""
    return _svc.detail(slug=slug)


@router.get("/skills")
def browse(q: str = Query("", max_length=80), category: str = Query("", max_length=40),
           sort: str = Query("hot", pattern="^(hot|new|rating)$"),
           page: int = Query(1, ge=1, le=200),
           _admin: str = Depends(require_admin)) -> dict:
    return _svc.browse(q=q, category=category, sort=sort, page=page)


@router.get("/skills/{slug:path}/{version}/download")
def download(slug: str, version: str, _admin: str = Depends(require_admin)):
    """把安装包原样交给用户。

    **不管 A 类 B 类都给。** 这是"不一键安装"与"完全不能用"之间的那条路：
    用户可以下下来自己看一眼脚本、自己决定要不要放进技能库。
    连这个都不给，"出于安全考虑不支持"就变成了纯粹的功能缺失。
    """
    _require_enabled()
    from fastapi.responses import Response

    _meta, blob, _headers = _fetch_package(slug, version)
    from app.core import audit
    audit.record("skill_market", "download", target=f"{slug}@{version}")
    fname = slug.replace("/", "__") + f"-{version}.tar.gz"
    return Response(blob, media_type="application/gzip",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


@router.post("/preview")
def preview(body: PreviewBody, _admin: str = Depends(require_admin)) -> dict:
    """拉包、校验、静态分析，把**能力清单**交给用户。安装前必经这一步。

    这里做的分析和门道那边上架时做的是两回事：那边判"能不能上架"，
    这里判"要不要让它落到我这台机器上"。市场源是可以换的，所以这一步不能省。
    """
    return _svc.preview(body=body)


@router.post("/install")
def install(body: InstallBody, _admin: str = Depends(require_admin)) -> dict:
    """安装。必须带 preview 给出的 confirm_token —— 没看过清单就装不了。"""
    return _svc.install(body=body)


@router.post("/uninstall")
def uninstall(body: UninstallBody, _admin: str = Depends(require_admin)) -> dict:
    """卸载。走回收站而不是直接删 —— 误删一个改过的 Skill 是能挽回的。"""
    return _svc.uninstall(body=body)
