"""内置数据源名单：叫什么、密钥存在哪个键、在 IvyeaAgent 的 MCP 里叫什么、能不能经 ops 中转。

**底层模块，不依赖任何业务模块**（2026-12-16 抽出来）：连接中心、agent_mcp、auto_wire_sources
要名单，source_catalog 要汇总状态 —— 名单放在汇总里会让它们互相依赖（架构守卫抓到过环）。
加一家内置数据源只改这里。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict


@dataclass(frozen=True)
class Builtin:
    id: str
    label: str
    use: str
    auth: str
    #: hub_settings 里的密钥键（市场数据卡按它探测）
    key: str = ""
    #: 「填了没有」：这几个键任一非空就算（默认就是 key 自己）
    keys: tuple[str, ...] = ()
    #: 键判断不了时（多账号等）用的函数，"模块:函数" 返回 bool；用字符串是为了本模块不依赖业务模块
    configured_by: str = ""
    #: IvyeaAgent 的 ~/.ivyea/mcp.json 里对应的服务器名（ops 自动同步进去的那几台）
    agent_server: str = ""
    #: ops 自动把密钥同步成 agent_server（删了下次保存设置又会回来）
    managed: bool = False
    #: 能经 ops 共享层 ``ivyea_datasource_call`` 中转（shared_layer.datasources._builtin 支持的）
    relay: bool = False
    #: 「市场数据」那张连接卡探测的一家（检查结果在它的 sources 里）
    market: bool = False
    #: 检查结果在连接中心哪张卡（market 以外的独立卡）
    conn: str = ""
    #: IvyeaAgent 自己就有这家的工具（凭据也存在它那边），不经 MCP
    agent_native: bool = False
    #: 填了 Key 后 ops 自动把它接成的自定义源 id（auto_wire_sources）。清单里并进这一行，不另列
    custom_id: str = ""


BUILTINS: tuple[Builtin, ...] = (
    Builtin("sorftime", "Sorftime", "市场调研、关键词、类目、评论", "API Key", key="sorftime_key",
            agent_server="sorftime", managed=True, relay=True, market=True),
    Builtin("sellersprite", "卖家精灵", "选品与流量词", "API Key", key="sellersprite_key",
            agent_server="sellersprite", managed=True, relay=True, market=True),
    Builtin("sif", "SIF", "关键词与流量补充数据", "MCP 密钥", key="sif_key",
            agent_server="sif_mcp", managed=True, market=True, custom_id="sif-mcp"),
    Builtin("lingxing", "领星 ERP", "店铺、广告、利润数据（写操作另有开关）", "OpenAPI 应用凭证",
            keys=("lingxing_mcp_key",), configured_by="app.services.lingxing_openapi:is_configured",
            agent_server="lingxing", conn="lingxing"),
    Builtin("amazon", "亚马逊官方 API", "店铺订单、库存、广告（实时）", "卖家授权", conn="amazon", agent_native=True),
)

BY_ID: Dict[str, Builtin] = {b.id: b for b in BUILTINS}
#: 「市场数据」卡探测的那几家：密钥键 → 名字（connections 用）
MARKET_KEYS: Dict[str, str] = {b.key: b.label for b in BUILTINS if b.market}
#: ops 自动同步进 ~/.ivyea/mcp.json 的服务器名（agent_mcp 用；数据源中转那台另算）
MANAGED_SERVERS = frozenset(b.agent_server for b in BUILTINS if b.managed)
