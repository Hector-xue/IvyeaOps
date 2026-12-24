"""登记过的任务类型和应用 —— 服务器只能派「类型 + 参数」，节点那边再按自己的白名单查一遍。

加一种任务 = 在 ``TYPES`` 登记一行（参数白名单、风险等级）；节点认不得的类型直接拒绝，服务器这里也拒绝。
应用（``APPS``）是任务能在哪些软件 / 网站里动手：只是服务器侧的默认清单，真正生效的是节点本机的配置。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Tuple


@dataclass(frozen=True)
class TaskType:
    key: str
    label: str
    risk: str                      # R0 只读 / R2 会改东西（其中的 R3 步骤由节点逐步拦下等确认）
    params: Mapping[str, str]      # 参数名 → 类型（str / int / bool）；不在这里的参数一律丢掉
    required: Tuple[str, ...] = ()
    hint: str = ""
    defaults: Mapping[str, Any] = field(default_factory=dict)


MODES = ("dry", "background", "takeover")     # 演练（只说不做）/ 后台（不动鼠标，默认）/ 接管鼠标键盘

TYPES: Dict[str, TaskType] = {t.key: t for t in (
    *(TaskType("member."+source, "会员只读查询", "R1",
               {"query":"str","kind":"str","site":"str","expires":"int"}, ("query","kind","site","expires"),
               hint="仅能从已授权的数据网关派发") for source in ("sellersprite","helium10")),
    TaskType("member.lingxing", "领星店铺商品只读查询", "R1",
             {"query":"str","site":"str","kind":"str","shop":"str","expires":"int"},
             ("query","site","kind","shop","expires"), hint="仅能从已授权的数据网关派发"),
    TaskType("desk.ping", "测连通", "R0", {}, hint="看节点在不在、锁没锁屏、有哪些驱动"),
    TaskType("desk.inspect", "读窗口", "R0", {"app": "str", "region": "str"}, ("app",),
             hint="读一个应用当前窗口的控件（按钮、输入框、表格里的字），不动任何东西"),
    TaskType("desk.form", "业务表单", "R3", {"app": "str", "packet": "str"}, ("app", "packet"),
             hint="由已确认的刊登或广告工单派发，电脑再核对字段并等待提交确认"),
    TaskType("desk.goal", "按目标操作", "R2",
             {"app": "str", "goal": "str", "mode": "str", "max_steps": "int"}, ("app", "goal"),
             hint="在指定应用里完成一个目标；提交 / 发布 / 付款 / 删除这类步骤会停下等你确认",
             defaults={"mode": "background", "max_steps": 40}),
)}


@dataclass(frozen=True)
class App:
    key: str
    label: str
    hosts: Tuple[str, ...] = ()        # 网页类：只许在这些域名里动手
    windows: Tuple[str, ...] = ()      # 桌面类：窗口标题 / 进程名里含这些字


APPS: Dict[str, App] = {a.key: a for a in (
    App("lingxing", "领星 ERP（网页）", hosts=("erp.lingxing.com", "lingxing.com")),
    App("seller_central", "亚马逊卖家后台", hosts=("sellercentral.amazon.com", "sellercentral.amazon.co.uk",
                                              "sellercentral-europe.amazon.com", "sellercentral.amazon.co.jp",
                                              "sellercentral.amazon.ca", "sellercentral.amazon.com.mx")),
    App("ads_console", "亚马逊广告控制台", hosts=("advertising.amazon.com", "advertising.amazon.co.uk",
                                             "advertising.amazon.co.jp", "advertising.amazon.ca")),
    App("ziniao", "紫鸟浏览器", windows=("紫鸟", "SuperBrowser", "ziniao")),
)}


class TaskTypeError(ValueError):
    """任务类型 / 参数不合规：消息原样给用户看。"""


def clean(type_key: str, params: Mapping[str, Any]) -> Dict[str, Any]:
    """校验并规范一份任务参数：未登记的类型拒绝、未登记的参数丢掉、必填缺了拒绝、类型不对拒绝。"""
    t = TYPES.get(str(type_key or ""))
    if not t:
        raise TaskTypeError(f"没有这种任务：{type_key}（能派的：{'、'.join(TYPES)}）")
    out: Dict[str, Any] = dict(t.defaults)
    for name, kind in t.params.items():
        if name not in (params or {}) or params[name] in (None, ""):
            continue
        v = params[name]
        if kind == "str" and not isinstance(v, str):
            raise TaskTypeError(f"参数 {name} 要是文字")
        if kind == "int" and (isinstance(v, bool) or not isinstance(v, (str, int))):
            raise TaskTypeError(f"参数 {name} 要是 int")
        try:
            out[name] = int(v) if kind == "int" else bool(v) if kind == "bool" else str(v).strip()
        except (TypeError, ValueError):
            raise TaskTypeError(f"参数 {name} 要是 {kind}") from None
    missing = [n for n in t.required if out.get(n) in (None, "")]
    if missing:
        raise TaskTypeError(f"「{t.label}」缺参数：{'、'.join(missing)}")
    if "app" in out and out["app"] not in APPS:
        raise TaskTypeError(f"不认识的应用：{out['app']}（能用的：{'、'.join(APPS)}）")
    if "mode" in out and out["mode"] not in MODES:
        raise TaskTypeError(f"模式只能是 {'/'.join(MODES)}")
    if "max_steps" in out:
        out["max_steps"] = max(1, min(int(out["max_steps"]), 200))
    if type_key == "desk.form" and (len(out["packet"]) > 64000 or out["app"] == "ziniao"):
        raise TaskTypeError("请检查表单大小和目标网站")
    if "goal" in out:
        if len(out["goal"]) > 2000:
            raise TaskTypeError("目标过长，请缩短到 2000 字内")
    if len(out.get("region", "")) > 150:
        raise TaskTypeError("窗口区域名过长")
    return out


def catalog() -> Dict[str, Any]:
    """给前端 / 节点看的清单（节点 hello 时拿它和自己的白名单比对）。"""
    return {
        "types": [{"key": t.key, "label": t.label, "risk": t.risk, "params": dict(t.params),
                   "required": list(t.required), "hint": t.hint} for t in TYPES.values() if t.key != "desk.form" and not t.key.startswith("member.")],
        "apps": [{"key": a.key, "label": a.label, "hosts": list(a.hosts), "windows": list(a.windows)} for a in APPS.values()],
        "modes": list(MODES),
    }
