"""选品的数据源：能力登记 + 适配器注册表。

**能力**是 SOP 每一步要的那类数据。一个数据源实现了哪些能力就在它的 :class:`Source` 里登记哪些；
引擎按能力取数，没登记的能力那一步如实标「这个数据源没有这项数据」，不编、不留空壳。

每家一个适配器文件（``source_<id>.py``），都提供：``configured()`` / ``cost_rules()`` / 一个会话类
（``session()`` 异步上下文，方法见 ``source_sorftime.SorftimeSelection``）。这里只登记、不写任何一家的细节，
也不按 id 分叉 —— 加一家 = 写一个适配器文件 + 在 :data:`REGISTRY` 加一行。

适配器按需导入（:func:`_module`）：Helium 10 / 西柚的适配器要用 ``insight`` 里的关键词解析，
而 ``insight.fetch`` 又导入本模块 —— 顶层导入就成了循环依赖。

现状（2026-12-10 实调）：
- Sorftime：八项全有。
- Helium 10：机会池（商品库按类目归并）、ASIN 反查、Top100 算类目报告、关键词、买家声音（逐个 ASIN 的评价分析）；
  没有类目销量的按月历史、1688、专利。
- 西柚：机会池（市场洞察类目搜索）、ASIN 反查、类目报告 + 近三年按月走势、Top100、关键词；
  附加项「类目洞察」（勾选才花，约 550 积分）：整个类目的品牌 / 商品集中度、新品份额、评分门槛、季节性，
  类目关键词换成按类目相关度的那份。**没有买家声音**：它的评价分析只有星级 / 评分数分布，不含评论内容
  （2026-12-10 实调 + 对方指南原话「分布数据不能说明具体差评原因」；之前这里写「买家声音要 500 积分」是错的）。
  没有 1688、专利。

**附加项**（:class:`Option`）：有些数据要额外花一笔、默认不取。适配器在 :class:`Source` 里登记，写清花多少、
解锁哪项能力；界面照登记画勾选框，引擎按勾上的附加项算这次有哪些能力 —— 都不认识任何一家。
"""
from __future__ import annotations

import importlib
from contextlib import asynccontextmanager
from dataclasses import dataclass
from types import ModuleType
from typing import Any, AsyncIterator, Dict, Optional, Tuple

#: 能力 → 说明（界面「数据从哪来」里展示）
CAPABILITY_LABELS: Dict[str, str] = {
    "discover": "找细分市场（品类词 / 大类 / 条件海选）",
    "resolve_asin": "ASIN 反查所属类目",
    "market": "类目报告、24 个月趋势、长尾分层",
    "competitors": "Top100 竞品（价格、销量、评论、FBA 费）",
    "keywords": "关键词详情与历史趋势、类目核心词",
    "voc": "竞品买家声音（Customers Say）",
    "sourcing": "1688 同款货源价",
    "patents": "专利检索",
    "category_insight": "整个类目的洞察（品牌 / 商品集中度、新品份额、评分门槛、季节性）",
}


@dataclass(frozen=True)
class Option:
    """一项要额外花钱、默认不取的数据。勾上才解锁 :attr:`unlocks` 里的能力，估算里加上 :attr:`cost`。"""
    key: str
    label: str
    desc: str                         # 界面上勾选框旁边那句：拿到什么、口径是什么
    cost: int                         # 大约多花多少（单位同数据源）
    unlocks: Tuple[str, ...]


@dataclass(frozen=True)
class Source:
    id: str
    label: str
    module: str                       # 适配器模块（按需导入）
    session_class: str                # 模块里的会话类名
    capabilities: Tuple[str, ...]
    unit: str                         # 额度的单位（剩 N 点 / 次 / 积分）
    #: 机会池里「月销」那一列是什么口径（各家不同，界面照实标）
    units_label: str
    #: 有些项这家口径不同 / 没有，写在界面上（每条一句）
    notes: Tuple[str, ...] = ()
    options: Tuple[Option, ...] = ()
    explicit: bool = False


REGISTRY: Dict[str, Source] = {s.id: s for s in (
    Source("web:sellersprite", "本机数据仓 · 卖家精灵", "app.services.selection.source_warehouse", "WarehouseSelection",
           ("discover", "resolve_asin", "market", "competitors", "keywords"), "次网页访问", "样本父体月销",
           ("按品类词使用选产品当前页，按 ASIN 只评估该商品。父体销量去重，子体价格和费用作参考。",
            "筛选用脚本取数。深度评估会使用所选智能体解读。"), explicit=True),
    Source("sorftime", "Sorftime", "app.services.selection.source_sorftime", "SorftimeSelection",
           ("discover", "resolve_asin", "market", "competitors", "keywords", "voc", "sourcing", "patents"),
           "点", "Top100 月销"),
    Source("helium10", "Helium 10", "app.services.selection.source_helium10", "Helium10Selection",
           ("discover", "resolve_asin", "market", "competitors", "keywords", "voc"),
           "次", "搜到商品月销",
           ("机会池是把销量靠前的商品按所属类目归并出来的，月销只算搜到的那些商品",
            "没有类目销量的按月历史：类目趋势 / 同比空着，季节性看关键词搜索量历史",
            "没有 1688 货源和专利检索")),
    Source("xiyou", "西柚", "app.services.selection.source_xiyou", "XiyouSelection",
           ("discover", "resolve_asin", "market", "competitors", "keywords"),
           "积分", "类目月销",
           ("机会池的月销是整个类目的（不只 Top100）",
            "没有买家声音：西柚的评价分析只有星级 / 评分数分布，不含评论内容",
            "没有 1688 货源和专利检索"),
           (Option("category_insight", "类目洞察",
                   "整个类目（不只 Top100）的品牌 / 商品集中度、新品份额、评分门槛、季节性，"
                   "类目关键词改用按类目相关度的那份。每个类目先生成一次洞察资源（500 积分），再查五项（约 50 积分）",
                   550, ("category_insight",)),)),
)}

#: 数据源 → 已实现的能力（引擎 / 界面按它判断哪一步能做）
CAPABILITIES: Dict[str, Tuple[str, ...]] = {k: s.capabilities for k, s in REGISTRY.items()}
LABELS: Dict[str, str] = {k: s.label for k, s in REGISTRY.items()}


def _module(source: str) -> ModuleType:
    return importlib.import_module(REGISTRY[source].module)


def configured(source: str) -> bool:
    if source not in REGISTRY:
        return False
    return bool(_module(source).configured())


def primary() -> Optional[str]:
    """默认用哪家：登记顺序里第一个配好的。没配返回 None。"""
    for source in REGISTRY:
        if not REGISTRY[source].explicit and configured(source):
            return source
    return None


def chosen_options(source: Optional[str], picked: Any) -> Tuple[Option, ...]:
    """这次勾上的、这家确实有的附加项（别家的 key、乱填的值一律忽略）。"""
    keys = {str(k) for k in picked} if isinstance(picked, (list, tuple, set)) else set()
    spec = REGISTRY.get(source or "")
    return tuple(o for o in spec.options if o.key in keys) if spec else ()


def capabilities_for(source: Optional[str], picked: Any = ()) -> Tuple[str, ...]:
    """这家本来有的能力 + 勾上的附加项解锁的能力。"""
    base = CAPABILITIES.get(source or "", ())
    extra = [c for o in chosen_options(source, picked) for c in o.unlocks if c not in base]
    return tuple(base) + tuple(dict.fromkeys(extra))


def cost_rules(source: Optional[str] = None) -> Dict[str, int]:
    """扣点规则（界面按它随画像实时估算，不在前端另写一份）。"""
    return dict(_module(source or "sorftime").cost_rules())


def estimate_cost(profile: Dict[str, Any], source: Optional[str] = None) -> int:
    """一次深度评估大约扣多少（单位见 :attr:`Source.unit`），界面上提前告诉用户。"""
    rules = cost_rules(source)
    picked = profile.get("options") or ()
    caps = capabilities_for(source or "sorftime", picked)
    total = rules["base"] + sum(o.cost for o in chosen_options(source or "sorftime", picked))
    if "voc" in caps:
        total += int(profile.get("voc_top") or 0) * rules["voc_each"]
    if profile.get("patents") and "patents" in caps:
        total += rules["patents"]
    return total


def describe(source: str) -> Dict[str, Any]:
    """界面要的这家的说明：单位、机会池月销口径、能力清单、口径差异、扣费规则、附加项。
    能力里 ``option`` 是解锁它的附加项（本来没有、勾上才有）。"""
    s = REGISTRY[source]
    unlock = {c: o.key for o in s.options for c in o.unlocks}
    return {"id": s.id, "label": s.label, "unit": s.unit, "units_label": s.units_label, "notes": list(s.notes),
            "capabilities": [{"key": k, "label": v, "ok": k in s.capabilities, "option": unlock.get(k)}
                             for k, v in CAPABILITY_LABELS.items()],
            "options": [{"key": o.key, "label": o.label, "desc": o.desc, "cost": o.cost} for o in s.options],
            "cost": cost_rules(source)}


@asynccontextmanager
async def open_session(source: str, picked: Any = ()) -> AsyncIterator[Any]:
    """``picked``：勾上的附加项 key。会话按它决定要不要走花钱的那条路（例：类目关键词换来源）。"""
    if source not in REGISTRY:
        raise ValueError(f"数据源 {source} 还不能跑选品 SOP")
    cls = getattr(_module(source), REGISTRY[source].session_class)
    async with cls.session(options=tuple(o.key for o in chosen_options(source, picked))) as s:
        yield s
