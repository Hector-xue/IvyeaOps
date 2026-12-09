"""GET /api/settings  ·  PATCH /api/settings  ·  GET /api/settings/health"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from app.core import hub_settings as _hs
from app.core.security import require_user
from app.services.settings_center import (
    _SECRET_KEYS,
    SettingsPatch,
    TestRequest,
    FeishuAction,
    AmazonConfig,
    AmazonAction,
    SearchConfig,
    ModelCatalogBody,
)


from app.services import settings_center as _svc

router = APIRouter()


@router.get("/settings")
async def get_settings(_u: str = Depends(require_user)):
    return {"settings": _hs.visible(), "secret_keys": _SECRET_KEYS}


@router.patch("/settings")
async def patch_settings(body: SettingsPatch, _u: str = Depends(require_user)):
    return await _svc.patch_settings(body=body)


@router.get("/settings/feishu")
async def feishu_setup_status(probe: bool = False, _u: str = Depends(require_user)):
    """向导要显示的全部状态。``probe=1`` 会真的去飞书换一次 token。"""
    return await _svc.feishu_setup_status(probe=probe)


@router.post("/settings/feishu")
async def feishu_setup_action(body: FeishuAction, _u: str = Depends(require_user)):
    """向导的动作：列群 / 列成员 / 发测试 / 存白名单 / 配巡检任务。"""
    return await _svc.feishu_setup_action(body=body)


@router.get("/settings/search")
def search_status(_u: str = Depends(require_user)):
    """Agent 联网搜索用的是哪一家。密钥只存在 Agent 那边。"""
    return _svc.search_status()


@router.post("/settings/search")
def search_configure(body: SearchConfig, _u: str = Depends(require_user)):
    """填一个密钥，是哪一家由 Agent 认并真打一次。"""
    return _svc.search_configure(body=body)


@router.get("/settings/amazon")
async def amazon_status(_u: str = Depends(require_user)):
    return await _svc.amazon_status()


@router.post("/settings/amazon")
async def amazon_configure(body: AmazonConfig, _u: str = Depends(require_user)):
    return await _svc.amazon_configure(body=body)


@router.post("/settings/amazon/action")
async def amazon_do(body: AmazonAction, _u: str = Depends(require_user)):
    """verify（真打一次接口）/ profiles（列广告档案，用来填 profileId）。"""
    return await _svc.amazon_do(body=body)


@router.post("/settings/model-catalog")
async def model_catalog(body: ModelCatalogBody, _u: str = Depends(require_user)):
    """列出某个槽位当前那套账号能用哪些模型。**永远不回显密钥。**"""
    return await _svc.model_catalog(body=body)


@router.post("/settings/test")
async def test_setting(body: TestRequest, _u: str = Depends(require_user)):
    """Probe one config key with the provided (or stored) value."""
    return await _svc.test_setting(body=body)


@router.post("/settings/self-check")
async def self_check_settings(_u: str = Depends(require_user)):
    """一键自检：对每个已配置项跑真实在线测试，返回 ok/err/skip 矩阵。"""
    return await _svc.self_check_settings()


@router.post("/settings/autodetect")
async def autodetect_settings(_u: str = Depends(require_user)):
    """Scan the host for known integration paths and return suggestions."""
    return await _svc.autodetect_settings()


@router.get("/settings/ai-log")
def ai_call_log(_u: str = Depends(require_user)):
    """Recent text-AI chain calls — which provider answered, for observability."""
    return _svc.ai_call_log()


@router.get("/settings/health")
async def settings_health(_u: str = Depends(require_user)):
    """Quick connectivity / existence check for every configured service."""
    return await _svc.settings_health()
