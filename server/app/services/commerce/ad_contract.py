"""已登记的广告调整字段、领星请求与回执。"""
from __future__ import annotations

from typing import Any, Dict, List

from app.services import lingxing_service as _gw

PUT_SP_CAMPAIGN_ROUTE = "/basicOpen/adReport/manage/putSpCampaign"

# Supported write operations. All SP `put*` endpoints share one shape:
# {sid, <array>:[{<id_field>, isBaseValue:0, state?, <num_field>/budget}]}. Each
# op carries its numeric field (for magnitude guardrail + snapshot/rollback) and,
# where a read exists, the dataset to snapshot the live value before executing.
_F_STATE = {"name": "new_state", "label": "状态", "type": "select", "options": ["", "enabled", "paused"]}


def _modify_fields(id_label: str, val_label: str) -> List[Dict[str, Any]]:
    return [
        {"name": "target_id", "label": id_label, "type": "text", "required": True},
        {"name": "target_name", "label": "名称(可选)", "type": "text"},
        {"name": "new_value", "label": f"目标{val_label}", "type": "number"},
        _F_STATE,
    ]


OP_TYPES: Dict[str, Dict[str, Any]] = {
    "campaign_budget": {
        "category": "modify", "label": "广告活动·预算/启停", "route": PUT_SP_CAMPAIGN_ROUTE,
        "array": "campaigns", "id_field": "campaignId", "num_field": "daily_budget", "num_label": "日预算",
        "snapshot_dataset": "sp_campaigns", "snapshot_id": "campaign_id", "snapshot_value": "daily_budget",
        "reversible": True, "fields": _modify_fields("活动ID", "日预算"),
    },
    "keyword_bid": {
        "category": "modify", "label": "关键词·竞价/启停", "route": "/basicOpen/adReport/manage/putSpKeyword",
        "array": "keywords", "id_field": "keywordId", "num_field": "bid", "num_label": "竞价bid",
        "snapshot_dataset": "sp_keywords", "snapshot_id": "keyword_id", "snapshot_value": "bid",
        "reversible": True, "fields": _modify_fields("关键词ID", "竞价"),
    },
    "target_bid": {
        "category": "modify", "label": "定向·竞价/启停", "route": "/basicOpen/adReport/manage/putSpTarget",
        "array": "targetingClauses", "id_field": "targetId", "num_field": "bid", "num_label": "竞价bid",
        "snapshot_dataset": "sp_targets", "snapshot_id": "target_id", "snapshot_value": "bid",
        "reversible": True, "fields": _modify_fields("定向ID", "竞价"),
    },
    "adgroup_bid": {
        "category": "modify", "label": "广告组·默认竞价/启停", "route": "/basicOpen/adReport/manage/putSpAdGroup",
        "array": "adGroups", "id_field": "adGroupId", "num_field": "defaultBid", "num_label": "默认竞价",
        "snapshot_dataset": "sp_adgroups", "snapshot_id": "ad_group_id", "snapshot_value": "default_bid",
        "reversible": True, "fields": _modify_fields("广告组ID", "默认竞价"),
    },
    # --- add-type ops (create entities; reversal differs) -------------------
    "add_keyword": {
        "category": "add", "label": "加词(投放关键词)", "route": "/basicOpen/adReport/spTarget/addKeywords",
        "body_key": "keywords", "has_bid": True, "reversible": False,
        "match_options": ["EXACT", "PHRASE", "BROAD"],
        "fields": [
            {"name": "campaign_id", "label": "活动ID", "type": "text", "required": True},
            {"name": "ad_group_id", "label": "广告组ID", "type": "text", "required": True},
            {"name": "keyword_text", "label": "关键词", "type": "text", "required": True},
            {"name": "match_type", "label": "匹配", "type": "select", "options": ["EXACT", "PHRASE", "BROAD"]},
            {"name": "bid", "label": "竞价", "type": "number"},
        ],
    },
    "negate_keyword": {
        "category": "add", "label": "否词(加否定关键词)", "route": "/basicOpen/adReport/spTarget/addNegativeKeywords",
        "body_key": "negativeKeywords", "has_bid": False, "reversible": True,
        "archive_route": "/basicOpen/adReport/spTarget/archiveNegatives",
        "match_options": ["negativeExact", "negativePhrase"],
        "fields": [
            {"name": "campaign_id", "label": "活动ID", "type": "text", "required": True},
            {"name": "ad_group_id", "label": "广告组ID(空=活动级)", "type": "text"},
            {"name": "keyword_text", "label": "否定词", "type": "text", "required": True},
            {"name": "match_type", "label": "匹配", "type": "select", "options": ["negativeExact", "negativePhrase"]},
        ],
    },
}


def build_body(intent: Dict[str, Any]) -> Dict[str, Any]:
    """Construct the request body for any supported op type."""
    op = OP_TYPES.get(intent.get("op_type") or "")
    if not op:
        raise _gw.LingXingError(f"未知操作类型: {intent.get('op_type')}")
    if op["category"] == "add":
        item: Dict[str, Any] = {
            "campaignId": str(intent["campaign_id"]),
            "keyword": intent["keyword_text"],
            "matchType": intent["match_type"], "state": "ENABLED",
        }
        if intent.get("ad_group_id"):
            item["adGroupId"] = str(intent["ad_group_id"])
        if op.get("has_bid") and intent.get("bid") is not None:
            item["bid"] = float(intent["bid"])
        return {"sid": int(intent["sid"]), op["body_key"]: [item]}
    ch = intent.get("change") or {}
    nf = op["num_field"]
    item: Dict[str, Any] = {op["id_field"]: int(intent["target_id"]), "isBaseValue": 0}
    if ch.get("state"):
        item["state"] = ch["state"]
    if ch.get(nf) is not None:
        if nf == "daily_budget":  # campaign budget is a nested object
            item["budget"] = {"budgetType": "DAILY", "budget": float(ch[nf])}
        else:                      # keyword/target bid, adgroup defaultBid
            item[nf] = float(ch[nf])
    return {"sid": int(intent["sid"]), op["array"]: [item]}


def _extract_target_ids(res: Any) -> List[str]:
    """Pull the created targetId(s) from an add-keyword/negative response."""
    ids: List[str] = []
    data = (res or {}).get("data") if isinstance(res, dict) else None
    if isinstance(data, dict):
        for key in ("success", "successTargets", "results", "successKeywords"):
            v = data.get(key)
            if isinstance(v, list):
                for it in v:
                    tid = (it or {}).get("targetId") or (it or {}).get("keywordId")
                    if tid:
                        ids.append(str(tid))
    return ids
