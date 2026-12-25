"""One concrete address per public route plus scenario-specific deep links."""

import re
from pathlib import Path

ROUTES = {
    "/login?as=anon": ("/login", "密码"),
    "/": ("/console", "目标模式"),
    "/console": ("/console", "目标模式"),
    "/bots": ("/bots", "工作单"),
    "/bots/m0000000001": ("/bots/m0000000001", "露营椅市场调研"),
    "/capabilities": ("/capabilities", "社区市场"),
    "/approvals": ("/approvals", "待审批"),
    "/community-market": ("/capabilities?tab=community", "社区市场"),
    "/automation": ("/automation", "自动化"),
    "/schedules?task=S-1": ("/automation?step=task:S-1", "自动化"),
    "/dashboard": ("/dashboard", "大盘"),
    "/store": ("/store", "广告"),
    "/warehouse": ("/warehouse", "本机数据仓"),
    "/asin/B0CHAIR001": ("/asin/B0CHAIR001", "B0CHAIR001"),
    "/inbox": ("/inbox", "收件箱"),
    "/bi": ("/bi", "经营分析"),
    "/tools": ("/tools", "分析工具"),
    "/skill/trash": ("/capabilities?tab=skills&seg=manage&sub=trash", "回收站"),
    "/terminal": ("/terminal", "终端"),
    "/servmon": ("/servmon", "监控"),
    "/news": ("/dashboard", "大盘"),
    "/brain": ("/brain", "知识库"),
    "/agents": ("/agents", "Claude"),
    "/listing": ("/listing", "Listing"),
    "/freight": ("/dashboard", "大盘"),
    "/market": ("/market", "市场调研"),
    "/playbook": ("/playbook", "打法推荐"),
    "/keywords": ("/keywords", "关键词"),
    "/users": ("/users", "账号"),
    "/assistant": ("/console", "目标模式"),
    "/imagegen": ("/console", "目标模式"),
    "/image-translate": ("/image-translate", "翻译"),
    "/idea-skill": ("/capabilities?tab=skills&seg=create", "创建"),
    "/skill-tools?tool=inspect": ("/capabilities?tab=skills&seg=run&tool=inspect", "运行"),
    "/skill-hub?tab=manage&tool=inspect": ("/capabilities?tab=skills&seg=manage&tool=inspect", "管理"),
    "/deep-analysis": ("/tools", "分析工具"),
    "/lingxing?tab=operate": ("/store", "工单"),
    "/hub-settings": ("/hub-settings", "配置"),
    "/__unknown": ("/__unknown", "这个页面不存在"),
}

ADS = "/store?gw=shop&source=web&tab=ads&seg=suggest"
FEE = "/store?gw=shop&source=web&tab=profit&feeOnly=1&slowOps=1"
TICKETS = "/store?gw=shop&source=web&tab=tickets&ticketMix=1"
GALLERY = "/image-translate?manyImages=1"
PROMO = "/store?gw=shop&source=web&tab=promo&promoFixture=long"
SETUP = "/console?setup=1"
CASES = {
    ADS: ("/store", "reading light"),
    FEE: ("/store", "12.34"),
    TICKETS: ("/store", "暂无本机广告工单"),
    PROMO: ("/store", "促销"),
    GALLERY: ("/image-translate", "翻译"),
    SETUP: ("/console", "欢迎使用 IvyeaOps"),
    "/users?as=user": ("/dashboard", "大盘"),
    "/hub-settings?as=operator": ("/dashboard", "大盘"),
    "/automation?tab=rules": ("/automation", "自动建单"),
    "/bots?tab=employees": ("/bots", "数字员工"),
    "/bots?tab=patrol": ("/bots", "巡视"),
    "/bots?tab=discuss": ("/bots", "群聊讨论"),
    "/skill/market": ("/capabilities?tab=community", "社区市场"),
    "/skill/browse?name=example": ("/capabilities?tab=skills&seg=manage&name=example", "管理"),
    "/skill/settings": ("/capabilities?tab=skills&seg=manage&sub=settings", "管理"),
    "/store?gw=shop&source=web&tab=inventory": ("/store", "库存"),
    "/store?source=api&tab=ads&lxerr=1": ("/store", "504 upstream"),
    "/store?source=api&tab=ads&lxoff=1": ("/store", "领星"),
    "/store?source=api&tab=ads&seg=launch": ("/store", "起步与规则"),
    "/store?source=api&tab=promo": ("/store", "促销"),
    "/store?source=api&tab=profit": ("/store", "利润"),
}
TABS = {
    "/dashboard": {"keyword": "关键词", "competitor": "竞品", "own": "自有 ASIN"},
    "/bi": {"sales": "销售与流量", "ads": "广告", "profit": "利润", "detail": "明细"},
    "/brain": {"governance": "治理中心", "memory": "记忆", "upload": "上传", "pages": "页面"},
    "/capabilities": {"auth": "授权", "agents": "智能体", "mcp": "MCP"},
    "/warehouse": {"health": "数据健康", "connect": "我的账号", "help": "演示", "records": "记录"},
}
for page, tabs in TABS.items():
    for key, label in tabs.items():
        CASES[page + "?tab=" + key] = (page, label)


def check_inventory():
    source = (Path(__file__).resolve().parents[3] / "client/src/App.tsx").read_text(encoding="utf-8")
    declared = {"/" + s.lstrip("/") for s in re.findall(r'<Route\s+path="([^"]+)"', source)}
    dynamic = {
        "/bots/m0000000001": "/bots/:id",
        "/asin/B0CHAIR001": "/asin/:asin",
        "/skill/trash": "/skill/*",
        "/__unknown": "/*",
    }
    covered = {dynamic.get(key, key) for key in (p.split("?")[0] for p in ROUTES)}
    if not declared or declared != covered:
        raise AssertionError(f"Update route inventory and tests: {sorted(declared ^ covered)}")
