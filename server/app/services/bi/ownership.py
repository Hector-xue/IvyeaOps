"""领星 OpenAPI 归属。全局 sid 只在相应账号登记仍有效时才有意义。"""
from __future__ import annotations

import hashlib
import json
import re

from app.core import marketplaces
from app.core.errors import ServiceError


def parse_sids(raw):
    if raw is None or raw == "":
        return None
    parts = raw if isinstance(raw, (list, tuple)) else str(raw).replace("，", ",").split(",")
    if not parts or any(not re.fullmatch(r"-?[1-9][0-9]{0,17}", str(x).strip()) for x in parts):
        raise ServiceError(422, "请核对店铺编号")
    return list(dict.fromkeys(int(x) for x in parts))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def identities():
    """只保存本地身份摘要。账号停用、移除或换凭证即失效。"""
    from app.services import lingxing_openapi, lingxing_switches, store_accounts
    accounts = store_accounts.all_accounts()
    if len(accounts) == 1 and not accounts[0].appid and not accounts[0].secret:
        return {0: "offline"}
    if not lingxing_switches.is_master_enabled():
        return {}
    result = {}
    for acct in accounts:
        if acct.enabled and acct.configured:
            version = lingxing_openapi.access_version(acct)
            if version is None:
                continue
            if acct.index in result:
                raise ValueError("领星账号号段冲突，请先核对已授权的账号")
            identity = [acct.index, acct.id, acct.provider, lingxing_openapi._cred_tag(acct)]
            if version:
                identity.append(version)
            result[acct.index] = digest(identity)
    return result


def owner(sid, scopes):
    from app.services import store_accounts
    index, real = store_accounts.split_sid(sid)
    if not isinstance(sid, int) or isinstance(sid, bool) or sid <= 0 or not real or index not in scopes:
        raise ValueError("店铺不在领星当前授权范围")
    return scopes[index]


def site(row):
    sites = set()
    for key in ("marketplace_id", "country", "country_code", "site"):
        value = row.get(key)
        if value not in (None, ""):
            code = marketplaces.lookup(value, country=value, code=value)["code"]
            if not code:
                raise ValueError("领星站点无法确认，保留原日表")
            sites.add(code)
    if len(sites) > 1:
        raise ValueError("领星站点信息冲突，保留原日表")
    return next(iter(sites), "")


def seller_ref(row):
    return json.dumps({k: digest(str(row[k])) for k in ("seller_id", "seller_account_id") if row.get(k)})


def check_fields(fields, sid, day, expected_site, account, seller):
    """只认供应商声明的 sid，不把销售额、名称或请求本身当作回包归属。"""
    if "sid" in fields:
        value = str(fields["sid"]).strip()
        if not re.fullmatch(r"[1-9][0-9]{0,17}", value) or int(value) != sid:
            raise ValueError("产品表现店铺归属冲突，已保留原日表")
    if "erp_account" in fields and fields["erp_account"] != account:
        raise ValueError("产品表现账号不符，已保留原日表")
    for key in ("seller_id", "seller_account_id"):
        if fields.get(key) and digest(str(fields[key])) != seller.get(key):
            raise ValueError("产品表现卖家归属不符，已保留原日表")
    actual = site(fields)
    if actual and actual != expected_site:
        raise ValueError("产品表现站点不符，已保留原日表")
    if any(key in fields and fields[key] != day for key in ("day", "start_date", "end_date")):
        raise ValueError("产品表现日期不符，已保留原日表")


def check_row(row, sid, day, expected_site, account, seller):
    """验证所有层级，包括非首个 ASIN、父体和 MSKU。区分行本身与相关商品的归属。"""
    stack = [row]
    while stack:
        value = stack.pop()
        if isinstance(value, dict):
            check_fields(value, sid, day, expected_site, account, seller)
            stack.extend(v for v in value.values() if isinstance(v, (list, dict)))
        elif isinstance(value, list):
            stack.extend(value)
    for key, field in (("asins", "asin"), ("parent_asins", "parent_asin")):
        items = row.get(key)
        if items is None:
            items = []
        if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
            raise ValueError("产品表现商品归属格式异常，已保留原日表")
        ids = {str(i[field]).strip().upper() for i in [row, *items] if i.get(field)}
        if len(ids) > 1:
            raise ValueError("单店单商品日表存在冲突的商品标识，已保留原日表")
        if key == "asins" and "sid" not in row and ids - {"-", "--", "—"}:
            if not items or any("sid" not in i or not i.get(field) for i in items):
                raise ValueError("产品表现缺少可核对的商品店铺归属，已保留原日表")
