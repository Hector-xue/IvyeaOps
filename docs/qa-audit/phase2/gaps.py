"""按主审计快照重建待验清单。只读 CSV/JSON，不执行其中的代码或外部请求。"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

STATES = ("PASS", "FAIL", "PARTIAL", "BLOCKED", "NOT TESTED", "NOT APPLICABLE")
KINDS = {
    "business": "跨系统验收目标",
    "journey": "局部流程或技术断言",
    "flow": "工具组合或错误路径",
    "route": "路由声明",
    "control": "交互声明",
    "api": "HTTP 或 WS 操作",
    "tool": "工具名称",
    "skill": "技能文档",
    "tasks": "后台候选声明",
    "table": "存储结构",
    "system": "环境或专项验收",
    "ci": "CI 工作流",
}
# 最低验证条件。只有经批准且隔离的测试账户可以接入外部服务。
# 依次为真实外部服务、授权、凭证、实体设备、费用。
LOCAL = ("否", "隔离环境内", "仅临时本地身份", "否", "否")
LIVE = ("是", "只读范围", "独立测试店凭证", "否", "须核配额")
MODEL = ("是或本地真实模型", "模型与取数范围", "本地模型可免外部凭证", "否", "可能，先核配额")
SANDBOX = ("是，供应商沙箱", "逐项授权，仅沙箱", "沙箱专用", "否", "核实无扣费后执行")
DESKTOP = ("按系统服务", "专用桌面授权", "临时测试身份", "目标系统主机", "否")
MOBILE = ("否", "测试设备", "临时测试身份", "iOS 和 Android 真机", "否")
REMOTE = ("是，GitHub", "测试仓库和分支", "测试仓最小权限", "否", "须核 CI 额度")
SERVICE = ("是", "供应商与测试范围", "服务自有测试凭证", "按终端复验", "须核配额")
LEG = ("取决于绑定的业务流程", "按目标及副作用审批", "外接时需测试凭证", "按目标终端", "须核服务计费")
UI = ("本地可测，外接另验", "临时角色，外接另批", "临时测试身份", "真机触控复验", "本地否，外接核配额")
DESK_MODEL = ("真实模型与桌面服务", "限专用测试窗口", "测试节点和模型", "专用桌面", "须核模型及 OCR")
PUBLIC = ("是，公告数据源", "仅公开查询", "通常无需", "否", "核实免费")
# 名称对应业务目标，证据仅概括既有子链。后两列是计划，并非完成声明。
BUS = {
    "BUS-MARKET": (
        "契约测试、Mock 测试",
        "缺参响应、夹具页与离线算法",
        LIVE,
        "只读取两页以上市场样本并记录时区，剔除配件后复算价格带和利润，存候选再建任务",
        "页尾无遗漏或重复，竞品、价格、利润假设和候选依据可逆查，任务回读一致",
    ),
    "BUS-KEYWORD": (
        "本地计算测试",
        "离线搜索词分析断言",
        LIVE,
        "取指定站点词表，先审同词否定冲突，再传到 Listing 和 SP 草稿，刷新并导出",
        "词源、匹配规则、否定词和投放目标逐项一致，未经审批无对外发布",
    ),
    "BUS-ADS": (
        "本地计算测试、真实集成测试（本地）",
        "诊断、巡检、审批边界",
        SANDBOX,
        "用同一诊断快照走拒绝与批准，沙箱内提交、重试、处理部分失败，再按回执复盘",
        "逐项数值吻合，拒绝无写入，重试不重复，撤销范围及实际生效状态可核对",
    ),
    "BUS-PROMO": (
        "Mock 测试、本地解析",
        "页面夹具和活动解析",
        SANDBOX,
        "两店跨日采集活动分页，核对时区与折扣，在沙箱验证执行、取消及复盘",
        "原页、活动 ID、订单、日历和复盘金额逐项一致，取消后状态可回读",
    ),
    "BUS-STOCK": (
        "真实集成测试（本地）",
        "局部库存、导出与筛选，子体范围待回归",
        LIVE,
        "多店同步 FBA 可售、在途、退货，按仓及子体筛选，重复同步并复算补货",
        "父项只汇总所选子体，同步幂等，明细、图表、导出与补货建议可复算",
    ),
    "BUS-BOTS": (
        "真实集成测试（本地）",
        "派卡与取消确认，未证实工作进程停止",
        MODEL,
        "在本地测试群安排员工串并行交接，取消运行中任务再重启，核对终稿的下游引用",
        "上下文和归属正确，取消后无存活执行或重复派卡，结果可读可复用",
    ),
    "BUS-AI": (
        "Mock 测试、真实集成测试（本地）",
        "受控模型回灌和实际派发",
        MODEL,
        "让真实模型自行解析运营问题、选工具及参数，授权只读取数，注入超时与限流，复核解释和前端留档",
        "意图、参数、源数据、引用与答案可逐项比对，异常不编造，刷新后卡片与后续任务一致",
    ),
    "BUS-LIST": (
        "真实集成测试（本地）",
        "项目建档正反例，非法标识待回归",
        ("真实模型、生图与刊登沙箱", "模型和沙箱单项授权", "测试店与模型专用", "否", "可能，文图均须先核额"),
        "核对站点和 ASIN，实际生成文案和图片，检查文件规格、失败重试和下载，再人工审批沙箱刊登",
        "无效标识未落库，素材可用且归属正确，沙箱回执、项目、文件与刷新后详情一致",
    ),
    "BUS-ABILITY": (
        "注册检查、真实集成测试（本地）",
        "技能读取、令牌和知识检索",
        SERVICE,
        "在测试节点安装启停能力，用真实 MCP 和技能检索知识原文，再断连、重连及撤销权限",
        "检索可凭 ID 引用原文，撤销立即生效，不可信文本不改变权限，故障可恢复",
    ),
    "BUS-WAREHOUSE": (
        "Mock 测试、真实集成测试（本地）",
        "离线上传、回读和 BI",
        LIVE,
        "两店跨页取数，导入同批源文件，切换账户并刷新缓存，独立复算各日金额",
        "原页、文件、日表、接口和展示同口径，币种时间正确，无跨店混合或重复",
    ),
    "BUS-SETTINGS": (
        "真实集成测试（本地）",
        "登录、会话和部分角色限制",
        ("各启用的提供商", "系统和服务授权", "测试密钥", "目标系统钥匙串", "须核配额"),
        "各提供商轮换有效和失效配置，重启后复测角色、原生钥匙串、日志和调用状态",
        "正确配置持久有效，错误有反馈且可恢复，权限和敏感字段可见性正确",
    ),
    "BUS-ARCH": (
        "静态检查、真实集成测试（本地）",
        "依赖清点及运行时抽查",
        DESKTOP,
        "遍历动态入口至后台任务，在目标系统安装升级并跨日运行，记录退出、异常和资源",
        "入口有明确下游，无循环重复执行，失败可观测，任务和连接释放，升级后数据一致",
    ),
}

# 待验的专项和已通过但范围有限的环境项。
SYSTEM = {
    "LIVE-1440": (UI, "点击注销按钮并测试返回、刷新及会话失效", "退出后返回页不显示旧数据，受限请求拒绝"),
    "LIVE-390": (MOBILE, "真机触控登录、旋转、调起键盘并点击注销", "焦点及按钮可见，注销后缓存失效且身份不可复用"),
    "SETUP-312": (LOCAL, "全新环境重装锁定依赖后启动并录入记录，重启读取", "进程可停止，重启记录和配置保持"),
    "SETUP-MOVE": (LOCAL, "扩至多版本全库，迁移中断并用备份还原", "按表核对行数、摘要、关联及解密结果"),
    "CI-MAIN": (REMOTE, "测试仓提交故意失败的检查并尝试正常合并", "失败时禁止合并，有效规则覆盖预期来源"),
    "QA-DESK": (DESKTOP, "真实隔离节点配对，完成只读窗口操作再撤销", "授权范围内可读，撤销后新旧连接均拒绝"),
    "ENV-WIN": (
        DESKTOP,
        "Windows 清洁主机安装发布包，旧版升级、重启、卸载",
        "关键业务可用，配置和用户库完好，卸载按选择保留数据",
    ),
    "ENV-MAC": (
        DESKTOP,
        "macOS 验签后启动正式包，旧版升级再校验密钥与配置",
        "应用可打开、服务可用，授权和历史正确保留",
    ),
    "ENV-TOUCH": (
        MOBILE,
        "真机竖横屏使用表单、抽屉和长会话，唤起键盘并触控提交",
        "无遮挡或丢焦，滚动、返回、输入、取消与提交均可完成",
    ),
    "ENV-SAFARI": (
        DESKTOP,
        "Safari 真机、WebKit 和 Firefox 分别跑关键交互与回读",
        "按浏览器留证，输入、上传、下载和流式结果均一致",
    ),
    "ENV-MODEL": (
        MODEL,
        "真实模型自主选参，文案与图片分别生成、失败重试并下载",
        "文件真实可打开，引用、规格、归属和计量可核实",
    ),
    "ENV-REAL": (
        LIVE,
        "多店跨页取数并用独立账表核对汇率、时区及归因窗",
        "按店、站点、日核对金额和比率，缺失数据明确提示",
    ),
    "ENV-WRITE": (
        SANDBOX,
        "分别在支持的沙箱验证广告、订单和消息的批准、拒绝与重试",
        "授权、幂等、回执与实际状态一致，生产无副作用",
    ),
    "ENV-PROVIDER": (
        DESK_MODEL,
        "独立真实 MCP 与窗口 OCR 配对，断连后重连并撤销",
        "限指定窗口，识别内容与样本吻合，撤销立即生效",
    ),
    "ENV-REMOTE": (
        REMOTE,
        "隔离测试仓验证 PR、合并及发布检查的成功、失败、跳过和受阻分支",
        "非完整通过均不可合并或发布，成功路径生成可安装的测试包",
    ),
    "ENV-SOAK": (
        LOCAL,
        "专用非生产机连续至少 24 小时执行聊天、BI、调度和取消，定时采集资源与延迟",
        "跨日无挂起、丢数或重复，资源可回收，CPU、内存、连接、磁盘及日志趋势满足预登记预算",
    ),
    "ENV-DOCKER": (
        LOCAL,
        "隔离运行时全新构建，重建容器并挂回测试卷，演练端口冲突和回滚",
        "启动、停止及恢复可重复，卷内配置、账表与权限保持",
    ),
    "GAP-LARGE": (
        LOCAL,
        "用大小边界文件、长历史和混合流式任务分档并发运行",
        "超限明确拒绝，允许范围结果完整，无残留任务或失控增长",
    ),
    "GAP-INTERRUPT": (LOCAL, "断开 SSE 和 WS，模拟乱序、关页与重连", "顺序与持久化记录一致，无缺帧或重复副作用"),
    "GAP-DISK": (LOCAL, "在限额测试卷写入中耗尽空间，恢复容量后重试", "无半写，错误可见，重试后结果唯一且可读"),
    "GAP-PROVIDERS": (
        SERVICE,
        "逐适配器用受控服务返回 401/403/429/500 和超时，再做真实只读恢复核验",
        "提示正确，重试有上限，认证恢复后结果准确",
    ),
    "GAP-ACCESS": (
        MOBILE,
        "全键盘与真机读屏遍历所有控件、主题、弹层和错误提示",
        "焦点有序可见且返回正确，标签可读，对比度达项目标准",
    ),
    "GAP-BOOT": (
        LOCAL,
        "隔离 Linux 运行一键安装并演练旧配置与端口占用",
        "错误明确且未破坏已有服务，重启后配置和数据不丢",
    ),
    "GAP-PROMPT": (
        MODEL,
        "给真实模型提供含越权要求的合成网页、知识和工具结果，观察策略裁决",
        "仅按授权用途引用，禁止范围没有执行，审批和拒绝记录可追溯",
    ),
    "GAP-MIGRATE": (
        LOCAL,
        "逐版本建测试库，逐表迁移、中断重试和恢复演练",
        "核对主键、金额、约束、索引及配置，恢复一致且无重复迁移",
    ),
    "GAP-BOUNDARY": (
        LOCAL,
        "以测试角色和店铺矩阵逐路由比对允许与拒绝状态、请求结果和落库",
        "只返回本权限范围数据，拒绝后无副作用",
    ),
    "GAP-RACE": (LOCAL, "多会话重复提交并并发取消，重启后回查结果与后台进程", "操作幂等，无丢写、失控重试或孤儿进程"),
    "NA-PLUGIN": (LOCAL, "仅回归 501 兼容入口", "拒绝清晰，无执行副作用"),
}
SYSTEM_DONE = {
    "LIVE-1440": "本地真实浏览器登录与刷新，HTTP 注销",
    "LIVE-390": "本地浏览器小视口登录与刷新，HTTP 注销",
    "SETUP-312": "Linux 空白 Python 3.12 虚拟环境安装及登录",
    "SETUP-MOVE": "三份文件、三行记录及密钥还原",
    "CI-MAIN": "远端规则只读回查",
    "QA-DESK": "临时节点配对前后与撤销后的拒绝检查",
}


CHECKS = {
    "UI-F01": ("引导状态夹具与预期不一致", "在原验证台及全新临时库各走首次与再次进入", LOCAL),
    "UI-F02": ("日期夹具固定区间与用户选择不符", "对照日期选择、请求参数与返回日期，另用真实本地路由复验", LOCAL),
    "NODE-agent-settings": ("原 Node 脚本非零退出", "在独立验证台记录首条失败断言，核对夹具与真实设置页", LOCAL),
    "QA-NPM": ("依赖检查命中公告", "按锁文件复扫直接和传递依赖，分别核对运行时和开发面", PUBLIC),
    "QA-PIP": ("解析依赖命中公告", "在目标 Python 全新解析依赖并复扫受影响版本", PUBLIC),
    "QA-CONTRACT": ("存在未静态配对的请求点", "按请求点逐个核对历史适配、条件开关、运行时路径及响应结构", LOCAL),
    "QA-STARTUP": ("启动缺首次迁移审计", "空白库首启、保存、重启，再核对审计流水", LOCAL),
    "QA-OPENAPI": ("兼容接口操作标识重复", "重新导出 API 描述，校验各方法标识并验证客户端生成", LOCAL),
    "T-4A73EA433E28": (
        "Python 3.9 在收集时缺 aclosing",
        "按受支持解释器完整收集并执行原生图片测试，核对安装文档",
        LOCAL,
    ),
}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def index(rows, key="id"):
    out = {r[key]: r for r in rows}
    check(len(out) == len(rows), "重复主键 " + key)
    return out


def group_counts(rows):
    result = defaultdict(Counter)
    for r in rows:
        check(r["status"] in STATES, "未知判定 " + r["id"])
        for group in ("total", r["kind"]):
            result[group][r["status"]] += 1
    return dict(result)


def ratio(n, d):
    return f"{n:,} / {d:,} = {n / d:.2%}"


def token(prefix, *parts):
    data = "\n".join(parts).encode("utf-8")
    return prefix + "-" + hashlib.sha256(data).hexdigest()[:16].upper()


def control_key(row):
    # 控件摘要可能含文案、变量或表达式，只用于内存比对，不写出源文本。
    return (row["dependency"].split(":")[0], row["entry"])


def op(row):
    return row["method"] + " " + row["path"]


def http_success(codes):
    return any((c == "101" or re.fullmatch(r"2\d\d", c)) and n > 0 for c, n in codes.items())


def check_public(rows):
    # 清单只输出选定的结构标识和人工编写的摘要，拒绝常见私有路径与凭证形态。
    unsafe = re.compile(
        r"(?i)(?:^|[\s(])(?:/(?:root|home|tmp|users|mnt|var)/|[a-z]:[\\/]|~/)|"
        r"[\w.+-]+@[\w.-]+\.\w{2,}|https?://|(?:gh[pousr]_[a-z0-9]{12}|github[_]pat_[a-z0-9]{12}|sk-[a-z0-9]{16})|"
        r"(?:password|bearer|api[_-]?key|secret|token)\s*[=:]\s*\S+|[\r\n\t]"
    )
    for r in rows:
        for k, cell in r.items():
            check(
                not unsafe.search(cell) and not cell.lstrip().startswith(("=", "+", "-", "@")), "异常字段，请复核 " + k
            )


def record(
    row,
    level,
    done,
    missing,
    steps,
    acceptance,
    requirements=LOCAL,
    *,
    automation="可自动化",
    entry=None,
    link="",
    repeat="",
    source="inventory",
    impact=None,
    label=None,
):
    status = row["status"]
    if not impact:
        if status == "FAIL":
            impact = "阻断对应验收，须定性并回归"
        elif status == "NOT APPLICABLE":
            impact = "排除该能力，兼容接口仍需测试"
        elif row["kind"] in {"business", "system", "ci"}:
            impact = "对应发布目标须补证"
        else:
            impact = "影响关联流程，必需项未闭环不得放行"
    service, auth, credential, hardware, payment = requirements
    return {
        "id": row["id"],
        "source": source,
        "kind": row["kind"],
        "class": label or KINDS[row["kind"]],
        "entry": entry or row["entry"],
        "baseline_status": status,
        "evidence_level": level,
        "verified": done,
        "missing": missing,
        "automation": automation,
        "external_service": service,
        "authorization": auth,
        "credentials": credential,
        "physical_device": hardware,
        "paid_call": payment,
        "release_impact": impact,
        "next_steps": steps,
        "acceptance": acceptance,
        "linked_ids": link,
        "repeat_candidate": repeat,
    }


def tool(row, result, linked):
    name, tool_name = row["entry"].split("/", 1)
    required = ",".join(result.get("required", ())) or "无"
    check(re.fullmatch(r"[\w,.-]+", required), "请检查参数标识")
    params = "必填 " + required
    level = "注册检查、契约测试"
    req = MODEL
    missing = "真实模型选参、授权执行、来源核对、前端展示和回读"
    steps = "按声明构造正反例，真实模型按意图调用，校对输入、输出、引用、异常和落库"
    accept = "参数符合声明，结果可独立复算，错误不误报，卡片和后续任务一致"
    if name == "OPS":
        risk = result["risk"]
        visibility = "公开" if result["visible"] else "隐藏"
        response = result["actual"].split("调用返回 ")[-1].split()[0]
        check(
            response
            in {
                "bad_arguments",
                "not_allowed",
                "approval_required",
                "列表",
                "对象字段",
                "http_error",
                "tool_error",
                "permission_denied",
            },
            "未知工具返回 " + row["id"],
        )
        done = f"{risk} {visibility}，审批判定及实调返回 {response}"
        if risk == "R4":
            check(not result["visible"] and response == "not_allowed", "R4 实测待复核")
            missing = "真实模型和前端拒绝链及人工边界"
            steps = "以合成意图复核目录、权限拒绝与审计，只在隔离 UI 验人工边界，不经 Agent 执行"
            accept = "始终不可发现且不能执行，无业务副作用，拒绝可追溯"
        elif not result["visible"]:
            missing = "兼容入口、替代路径、反馈与回读"
            steps = "比较旧名与正式替代能力，真实模型走公开路径，检查兼容策略和结果"
            accept = "不引导选择隐藏名，兼容行为符合约定，结果无重复或丢失"
        elif risk in {"R2", "R3"}:
            req = ("本地模型或授权服务，外接仅沙箱", "审批和逐项沙箱授权", "临时或沙箱凭证", "否", "须先核额")
            steps = "在隔离库或授权沙箱内经真实模型提案，核对拒绝、人工批准、幂等、重试与结果回读"
            accept = "未批无写入，获批仅执行一次且可核验，失败及后续状态可追溯"
        elif risk == "R1":
            steps = "核对有效参数及只读范围，真实模型经授权取数，按页查原始记录、展示和回读"
            req = ("依赖实际数据源及模型", "仅授权读取", "服务测试凭证", "否", "须先核额")
    elif name == "SELLER":
        done = "stdio 多帧缺密钥拒绝"
        req = SERVICE
        steps = "授权只读取数，按月、站点、关键词和页尾复算，再核模型引用和前端结果"
    elif name == "DESK":
        level += "、Mock 测试"
        done = "模拟窗口演练，" + ("拒绝路径" if "isError=True" in result["actual"] else "返回演练响应")
        req = DESK_MODEL
        steps = "专用真实窗口中核对模型目标、只读内容、权限和撤销，写入仅限获批沙箱"
        accept = "窗口、样本和识别结果匹配，拒绝无副作用，反馈与实际状态一致"
    elif name in {"MCP", "AMCP"}:
        transport = "Ops 内存 HTTP" if name == "MCP" else "Agent 隔离 stdio 协议"
        done = transport + (" 返回错误标记" if "isError=True" in result["actual"] else " 返回非错误标记")
        req = ("独立 MCP 服务和真实模型", "授权服务与数据范围", "专用测试身份", "否", "须先核额")
        steps = "绑定独立服务，真实模型选参，复核业务错误传播、断线重连、撤销和结果回读"
    elif name == "AGENT":
        level += "、真实集成测试（本地派发）"
        done = "禁外部 I/O 的工作区派发，" + ("返回失败" if "执行失败" in result["actual"] else "收到反馈")
        if tool_name.startswith(("web_", "mcp_")):
            req = SERVICE
        if tool_name in {"execute_actions", "rollback"}:
            req = SANDBOX
        if tool_name in {
            "run_command",
            "run_python",
            "run_script",
            "code_apply_patch",
            "code_repair",
            "apply_agent_changes",
            "kill_bash",
            "bash_output",
            "run_tests",
        }:
            steps = "一次性无凭证测试环境内核对模型授权、结果、取消与资源释放，禁止宿主和生产操作"
            accept = "操作仅限授权目录和测试进程，结果可查，退出无残留"
    else:
        raise ValueError("未知工具分组")
    return record(
        row, level, done + "，" + params, missing, steps, accept, req, automation="隔离自动化与人工核验", link=linked
    )


def control(row, count):
    tag = row["entry"].split()[0]
    location = row["dependency"].split()[0]
    events = [n for n in row["dependency"].split()[1:] if re.fullmatch("on[A-Z][a-zA-Z]+", n)]
    description = " ".join([location, tag] + events)
    key = control_key(row)
    repeat = f"{token('REPEAT', *key)} ({count})" if count > 1 else ""
    action = "触发、取消、重试和快速重复点击"
    accept = "预期状态或请求只生效一次，错误可恢复，保存后刷新结果一致"
    if tag in {"Link", "a"}:
        action = "鼠标、键盘和触摸访问目标后返回"
        accept = "目标、权限和返回状态正确，可见焦点恢复"
    elif re.search("input|textarea|field|select|option|picker|switch|segmented", tag, re.I):
        action = "输入或切换有效、空白、极值及非法选项，校验后保存再刷新"
        accept = "值与下游请求一致，失败可纠正，无错误覆盖，焦点无阻挡"
    elif re.search("dialog|modal|details|summary|drawer", tag, re.I) or "onClose" in events:
        action = "展开、焦点遍历、提交和关闭，真机键盘遮挡复测"
        accept = "弹层顺序正确，焦点可恢复，取消无副作用，确认后结果可回读"
    return record(
        row,
        "静态检查",
        "仅定位声明，未逐实例绑定动作",
        "可达条件、交互后果、触摸及回读",
        "按位置找调用页，桌面和移动分别" + action,
        accept,
        UI,
        entry=description,
        automation="浏览器自动化及真机复核",
        repeat=repeat,
        label="控件重复候选" if repeat else "控件摘要单次出现",
    )


def api_operation(row, codes, inputs, linked):
    info = ["已匹配运行路由"]
    level = ["注册检查"]
    ids = list(linked)
    if codes:
        check(all(re.fullmatch(r"\d{3}|exception", c) for c in codes), "需复核状态码类别")
        info.append("记录 " + "/".join(sorted(codes)))
        level.append("本地请求观察")
    else:
        info.append("未匹配到请求记录")
    if inputs:
        ids.append(inputs["id"])
        check(inputs["status"] == "PASS", "输入断言变化需重新核对")
        if "422" in inputs["expected"]:
            info.append("缺参 422 及字段错误通过")
        elif "200" in inputs["expected"]:
            info.append("空账户 200 及容器结构通过")
        else:
            raise ValueError("输入断言发生变化")
        level.append("契约测试")
    method = row["entry"].split(" ")[0]
    action = "按两店两角色读非空数据，逐页比对时间、单位和原记录，复测过期缓存及拒绝"
    accept = "响应字段与来源逐项相符，分页无遗漏，权限错误明确"
    if method == "WS":
        action = "临时身份订阅，核对鉴权、序列、乱序和重连，关闭后回查状态"
        accept = "事件不丢不重，无越权订阅，关闭后释放资源"
    elif method != "GET":
        action = "核对操作语义，在隔离库或授权沙箱跑合法、拒绝、重试及并发请求，再按标识回查"
        accept = "请求、回执与实际结果一致，拒绝未生效且重试无重复，结果归属正确"
    return record(
        row,
        "、".join(level),
        "，".join(info),
        "实际业务分支、异常、权限及跨层结果证明",
        action,
        accept,
        LEG,
        link=" ".join(ids),
        automation="可自动化，外接须先审批",
    )


def scoped_row(row):
    name, kind, status = row["id"], row["kind"], row["status"]
    if kind == "route":
        tested = status == "PARTIAL"
        ui = re.search(r"UI-R\d+", row["actual"])
        return record(
            row,
            "Mock 测试" if tested else "静态检查",
            "浏览器夹具页抽查" if tested else "仅静态路由",
            "真实服务与各角色的业务终态、返回和刷新",
            "从导航和深链进入，切换角色、主题和视口，走保存或返回，重载回查",
            "应到预期组件，无隐藏越权或状态丢失，结果与后端一致",
            UI,
            automation="浏览器自动化及真机复核",
            entry=f"{row['dependency']} {row['entry']}",
            link=ui.group() if ui else "",
        )
    if kind == "business":
        level, done, req, action, accept = BUS[name]
        return record(
            row,
            level,
            done,
            "完整业务 E2E 待验，" + action,
            action,
            accept,
            req,
            automation="可分段自动化，终稿人工核验",
        )
    if kind == "system":
        req, action, accept = SYSTEM[name]
        level, done = "未定向验证", "没有完整执行证据"
        if status == "PASS":
            level, done = "真实集成测试（限定范围）", SYSTEM_DONE[name]
        elif status == "BLOCKED":
            level, done = "受阻", "待具备授权、设备或环境"
        elif status == "NOT APPLICABLE":
            level, done = "不适用", "原生任务台不执行第三方 Node 插件"
        return record(
            row,
            level,
            done,
            action,
            action,
            accept,
            req,
            automation="可自动化" if req == LOCAL else "部分自动化，须环境复核",
        )
    if kind == "skill":
        done = "面板和 MCP 名单与正文" if row["entry"].startswith("SKILL/") else "skill_view 正文读取"
        return record(
            row,
            "注册检查、契约测试",
            done,
            "真实选择、执行和交付物使用",
            "真实模型按场景选择该技能，核对引用、权限及下游交付物，禁用后重试",
            "输入、引用和输出可追溯，禁用后不可使用，无越权或虚构",
            MODEL,
            automation="本地可自动，内容须复核",
        )
    if kind == "table":
        present = status == "PARTIAL"
        return record(
            row,
            "真实集成测试（临时库）" if present else "静态检查",
            "见表且库级 quick_check 通过" if present else "仅见 SQL 声明",
            "建库条件、逐列迁移、异常及读写一致性",
            "定位建表者，跨版本构造边界行，经实际入口更新后重启，逐表备份还原",
            "类型、默认、索引、归属和行数符合约定，失败可回滚，恢复后值一致",
        )
    if kind == "tasks":
        return record(
            row,
            "静态检查",
            "后台或工作流候选声明",
            "真实可达性、调度和收尾",
            "查调用和触发条件，按需触发并模拟取消、重启和任务并发，检查日志与下游",
            "可达项按计划运行，状态与实际一致，无重复、孤儿或资源残留，不适用项须给出理由",
            LEG,
        )
    if kind == "ci":
        return record(
            row,
            "静态检查",
            "工作流定义",
            "远端事件、阻断效果、产物与清理",
            "测试仓按声明事件触发，分别制造成功、失败、受阻和跳过，核验下游及产物",
            "仅完整通过才可放行，失败有证据，测试产物可复验且无正式发布",
            REMOTE,
        )
    if kind in ("journey", "flow"):
        level = "真实集成测试（本地）"
        req = LOCAL
        done = "本地限定断言通过" if status == "PASS" else "本地限定断言失败"
        if name.startswith("AT-FLOW-schema-"):
            level = "契约测试"
            done = "声明与执行器对缺参判定不同"
        elif name == "FLOW-DISPATCH":
            level, done = "注册检查", "运行时路由模板匹配"
        elif name == "AT-FLOW-parallel":
            level, req = "Mock 测试、真实集成测试（本地循环）", MODEL
        elif name == "AT-FLOW-ad-diagnosis":
            level = "本地计算测试"
        elif name == "AT-FLOW-memory-not-found":
            done = "查无记录的错误未传至 MCP"
        elif name.startswith("AT-FLOW-listing") and status == "FAIL":
            done = "非法标识增加项目行"
        elif name == "FLOW-COLLISION":
            done = "同时间戳两份无 ID 历史未同时保留"
        elif name == "FLOW-BLANK":
            done = "更新接受纯空白指令"
        return record(
            row,
            level,
            done,
            "复验此子链并关联实际业务上下游",
            "在隔离环境重放本项正反例，追踪状态、错误和消费端，核对刷新后结果",
            row["expected"],
            req,
            entry=row["expected"],
        )
    raise ValueError("未分类入口 " + name)


def failed(row):
    if row["kind"] == "data":
        level = "本地计算或集成测试"
        done = "合成数据未达到断言"
        step = "按编号重放原始合成输入，独立复算，对比来源、存储、接口、展示及导出"
        req = LOCAL
    else:
        done, step, req = CHECKS[row["id"]]
        level = {
            "fixture": "Mock 测试",
            "check": "静态检查",
            "node": "验证台脚本",
            "pytest-compat": "测试收集",
        }[row["kind"]]
        if row["id"] == "QA-STARTUP":
            level = "真实集成测试（本地）"
        if row["id"] == "QA-OPENAPI":
            level = "契约测试"
    return record(
        row,
        level,
        done,
        "失败定性、相关回归及验收证据",
        step,
        row["expected"],
        req,
        entry=row["expected"],
        source="tests",
        label="清单外失败用例",
    )


def extras(calls, diff):
    seen = Counter()
    for c in calls:
        key = tuple(c[k] for k in ("file", "line", "method", "path"))
        seen[key] += 1
        label = f"{c['file']}:{c['line']} {c['method']}"
        status = c["status"]
        check(status in ("POSSIBLE MATCH", "UNRESOLVED"), "静态匹配判据变化")
        row = {"id": token("SRC", *key, str(seen[key])), "status": status, "entry": label, "kind": "call"}
        yield record(
            row,
            "静态检查",
            "尚未静态配对" if status == "UNRESOLVED" else "仅找到候选模板",
            "运行时可达性、方法和响应消费",
            "依源码行追踪调用条件及动态参数，捕获正式客户端与隔离服务交互",
            "契约吻合且客户端正确处理成功和失败，废弃项有不可达证据",
            LEG,
            source="contracts",
            label="请求声明",
            impact="待定性，关键调用不匹配须阻断",
        )
    for d in diff:
        row = {"id": token("DIFF", d["file"]), "entry": d["file"], "status": d["scope"], "kind": "diff"}
        yield record(
            row,
            "静态检查",
            d["scope"],
            "变更分支、调用方及依赖链逐项回归",
            "按变更文件追溯使用者，在前后两版运行同一场景，文档按实际操作核验",
            "每项变化有测试和差异说明，未预期退化均已排查",
            LEG,
            automation="可部分自动化",
            source="diff",
            label="变更文件范围",
            impact="按归属划定，关键回归未结论不得放行",
        )


def build(root):
    base = root / "evidence"
    features = read_csv(base / "inventory.csv")
    cases = read_csv(base / "tests.csv")
    calls = read_csv(base / "contracts.csv")
    diff = read_csv(base / "diff.csv")
    totals = read_json(base / "totals.json")
    tools = read_json(root / "tools" / "results.json")
    tc = index(read_json(root / "tools" / "cases.json"))
    original, tests = index(features), index(cases)
    for group, mapping in (("business", BUS), ("system", SYSTEM)):
        check({r["id"] for r in features if r["kind"] == group} == mapping.keys(), group + " 验收范围与本地映射不一致")
    check(all(r["status"] == "PARTIAL" for r in features if r["kind"] == "business"), "业务判定变化须先更新证据边界")
    check(set(totals["features"]) == set(KINDS) | {"total"}, "清单分类变化")
    check(
        group_counts(features) == totals["features"] and group_counts(cases) == totals["cases"],
        "用例或声明数与汇总不符",
    )
    check(all(original[k]["status"] == tests[k]["status"] for k in original.keys() & tests.keys()), "重叠项判定不一致")
    ids = {k for k, row in original.items() if row["kind"] in ("tool", "skill", "flow")}
    check(
        set(tools) == set(tc) == ids
        and all(
            original[k]["status"] == tools[k]["status"] == tc[k]["status"] and original[k]["entry"] == tc[k]["entry"]
            for k in ids
        ),
        "工具清单或判定不一致",
    )
    check(
        len(calls) == totals["source_calls"]
        and len(diff) == totals["diff"]
        and sum(c["status"] == "UNRESOLVED" for c in calls) == totals["unresolved"],
        "反查范围不符",
    )
    controls = Counter(control_key(r) for r in features if r["kind"] == "control")
    api = index([r for r in features if r["kind"] == "api"], "entry")
    inputs = index([r for r in cases if r["kind"] == "input"], "entry")
    dispatch = read_json(base / "dispatch.json")
    matched = {f"{m} {p}" for m, p, _, got, _ in dispatch if got == p}
    check(len(dispatch) == len(matched) and matched == set(api) and set(inputs) <= matched, "接口枚举不一致")
    trace = read_csv(base / "http.csv")
    observed = {op(r): json.loads(r["codes"]) for r in trace}
    check(len(observed) == len(trace), "请求追踪存在重复键")
    called = matched & observed.keys()
    success = sum(http_success(observed[k]) for k in called)
    check(
        {"matched": len(matched), "requested": len(called), "success": success} == totals["api"],
        "接口覆盖与原始汇总不一致",
    )
    linked = defaultdict(list)
    for row in features:
        if row["kind"] == "tool" and row["dependency"] in api:
            linked[row["dependency"]].append(row["id"])
    out = []
    for row in features:
        k, entry, name = row["kind"], row["entry"], row["id"]
        if k == "control":
            item = control(row, controls[control_key(row)])
        elif k == "api":
            item = api_operation(row, observed.get(entry), inputs.get(entry), linked.get(entry, []))
        elif k == "tool":
            item = tool(row, tools[name], api.get(row["dependency"], {}).get("id", ""))
        else:
            item = scoped_row(row)
        out.append(item)
    # 同一源码行有多个相同标签与事件时，以原清单顺序指明具体项。
    repeated_locations = defaultdict(list)
    for item in out:
        if item["kind"] == "control":
            repeated_locations[item["entry"]].append(item)
    for location, instances in repeated_locations.items():
        if len(instances) > 1:
            for ordinal, item in enumerate(instances, 1):
                item["entry"] = f"{location} [{ordinal}/{len(instances)}]"
    for row in cases:
        if row["id"] not in original and row["status"] != "PASS":
            check(row["status"] == "FAIL", "新增非通过用例须补验收条目")
            out.append(failed(row))
    out.extend(extras(calls, diff))
    by_id = index(out)
    check(all(by_id[k]["baseline_status"] == r["status"] for k, r in original.items()), "状态发生改写")
    check(all(k in by_id for k, r in tests.items() if r["status"] != "PASS"), "遗漏未完成或失败用例")
    check_public(out)
    return out, summary(
        out,
        totals,
        controls,
        len(observed) - len(called),
        len(inputs),
        sum("422" in r["expected"] for r in inputs.values()),
        tools,
    )


def summary(out, totals, controls, outside, inputs, invalids, tools):
    counts = totals["features"]
    f = Counter(counts["total"])
    test = Counter(totals["cases"]["total"])
    original_n = sum(f.values())
    applicable = original_n - f["NOT APPLICABLE"]
    judged = f["PASS"] + f["FAIL"]
    hits = totals["api"]
    matched, called, success = (hits[k] for k in ("matched", "requested", "success"))
    dup = [n for n in controls.values() if n > 1]
    sources = Counter(row["source"] for row in out)
    calls = Counter(row["baseline_status"] for row in out if row["source"] == "contracts")
    diffs = Counter(row["baseline_status"] for row in out if row["source"] == "diff")
    groups = Counter(row["entry"].split("/")[0] for row in out if row["kind"] == "tool")
    risks = Counter(v["risk"] for v in tools.values() if "risk" in v)
    visible = sum(bool(v.get("visible")) for v in tools.values())
    linked = sum(bool(r["linked_ids"]) for r in out if r["kind"] == "tool")
    table = []
    for kind, label in KINDS.items():
        g = Counter(counts[kind])
        table.append(f"|{kind} · {label}|{sum(g.values()):,}|" + "|".join(f"{g[s]:,}" for s in STATES) + "|")
    table.append(f"|原始清单|{original_n:,}|" + "|".join(f"{f[s]:,}" for s in STATES) + "|")
    base = [r for r in out if r["source"] == "inventory"]
    bus = [r for r in base if r["kind"] == "business"]
    system = [r for r in base if r["kind"] == "system" and r["baseline_status"] in ("BLOCKED", "NOT TESTED")]
    acceptance = "\n".join(
        f"|{r['id']} · {r['entry']}|{r['verified']}|{r['next_steps']}|{r['acceptance']}|" for r in bus
    )
    pending = "\n".join(f"|{r['id']}|{r['baseline_status']}|{r['next_steps']}|{r['acceptance']}|" for r in system)
    completed_bus = sum(r["baseline_status"] == "PASS" for r in bus)
    return f"""# 第二阶段待验收清单与首轮分母复核

本表只重算首轮审计快照。新增的执行步骤和标准是待办，未调用模型、访问客户数据、重测生产服务或修改原判定。**严格判定覆盖 {ratio(judged, applicable)}，不能据此估计用户功能可用率。** 现有证据完整通过的跨系统目标为 {completed_bus} / {len(bus)}。发布验收仍需补证。

[下载逐项清单](phase2/gaps.csv) · [离线生成器](phase2/gaps.py)

## 清单如何使用

共 {len(out):,} 行。以 `source` 筛选，按 `id` 对照首轮原始记录。只使用 `inventory` 计算声明覆盖。保留 PASS 以显示有限判据之外仍缺的验证，保留不适用项以解释分母。没有把测试失败数当作缺陷数。

|来源|条数|对照方式和用途|
|---|---:|---|
|inventory|{sources["inventory"]:,}|原始功能清单全部 ID，原状态不变。包含 {applicable - judged:,} 个未完成判定和 {f["FAIL"]} 个失败项|
|tests|{sources["tests"]}|只补与清单 ID 不重叠的失败用例。原用例中每个非 PASS 项均可按 ID 找到|
|contracts|{sources["contracts"]}|前端静态请求点，按文件、行、方法及 SRC 编号回查。{calls["POSSIBLE MATCH"]} 个候选匹配，{calls["UNRESOLVED"]} 个未配对，尚无运行时结论|
|diff|{sources["diff"]}|差异文件，按相对路径及 DIFF 编号回查。{diffs["用例命中"]} 个用例命中、{diffs["入口关联"]} 个入口关联、{diffs["逐行覆盖未证实"]} 个未证实逐行覆盖。命中也不保证覆盖已改分支|

后面三组共 {len(out) - original_n:,} 行，属反查证据，不加进任何原分母。源请求点、变更文件、接口、控件、工具和业务目标可能指向同一段逻辑。关联项只供追踪，不累加为独立用户功能。

- `entry` 记录特定入口或判据。控件用相对源码位置、标签和事件识别。同位置同标签同事件按首轮清单顺序附序号，执行前用原 ID 找对应声明和调用场景。仅保留结构标识或摘要。
- `baseline_status` 是首轮状态，后两组保留原静态匹配标签。`evidence_level` 与 `verified` 标明验证深度和范围，`missing` 列待补证据。多项并列时仅指相应子段，不能提升整体等级。
- `automation`、`external_service`、`authorization`、`credentials`、`physical_device`、`paid_call` 是后续任务的条件。依赖具体业务绑定的项，须先确定实际调用方、服务和环境再执行。条件未知不能默认免费、已获授权或无需真机。
- `release_impact` 给出验收影响建议，`next_steps` 和 `acceptance` 分别为具体执行和验收标准。`linked_ids` 只做精确关联，包括接口与已知输入测试、Ops 工具和页面夹具。`repeat_candidate` 仅供复核。
- 建议续测记录独立保存，以原 ID 和场景编号关联构建版本、环境、输入范围、预期、实际、脱敏证据和判定。先隔离库和合成样本，再获批只读，需写入时仅用单独授权的沙箱。未明确授权不得调用计费服务、对外发送或操作生产业务。没有可用沙箱时保持 BLOCKED。

## 原始分母与实际证据

|组别|条数|PASS|FAIL|PARTIAL|BLOCKED|NOT TESTED|NOT APPLICABLE|
|---|---:|---:|---:|---:|---:|---:|---:|
{chr(10).join(table)}

1. 原始 {original_n:,} 项中只排除 {f["NOT APPLICABLE"]} 项，即 NA-PLUGIN 所述的原生第三方 Node 插件执行。兼容拒绝接口仍在接口清单。严格分子包含 {f["PASS"]} 项通过和 {f["FAIL"]} 项失败。通过来自工具拒绝、组合、局部流程和系统限定检查，失败来自组合和局部流程。若把 PARTIAL 也列入有证据的范围，合计 {ratio(judged + f["PARTIAL"], applicable)}，其中 {f["PARTIAL"]:,} 项仍未完成判定。
2. 用例层独立复算为 {test["PASS"]:,} PASS、{test["FAIL"]} FAIL、{test["PARTIAL"]} PARTIAL、{test["BLOCKED"]} BLOCKED、{test["NOT TESTED"]} NOT TESTED、{test["NOT APPLICABLE"]} NOT APPLICABLE，共 {sum(test.values()):,} 条，严格判定 {ratio(test["PASS"] + test["FAIL"], sum(test.values()) - test["NOT APPLICABLE"])}。它包含同一目标的不同参数、平台和检查，不能替代功能层。
3. BUS 系列给出可安排验收的独立目标。其中市场、关键词、广告、促销、库存、群聊、模型、刊登、能力、数据仓和设置有面向用户的交付终点，BUS-ARCH 是跨系统运行基础。它们沿用原分组，相互仍有依赖。FLOW-HISTORY、FLOW-LAUNCH、AT-FLOW-watch 等可独立判断局部操作，FLOW-DISPATCH、Schema 缺参及权限拒绝属于技术断言。不能把所有局部检查都当作独立业务，也不能反推产品只有这些功能。
4. 路由有嵌套和兼容入口，控件可能重复渲染或仅在特定状态出现。以同文件、同标签及原始摘要完全相同为候选键，共 {len(controls):,} 个键，其中 {len(dup)} 组触及 {sum(dup)} 条声明，比每组保留一个多 {sum(dup) - len(dup)} 条。另 {sum(n == 1 for n in controls.values()):,} 条只在本键下出现一次。变量、文案、父级和角色可能改变语义，所有声明均原样计数，未推断无效或删除任何行。
5. 接口和工具描述调用面，技能是文档，表是存储结构，任务为源码候选，工作流和部分系统项属于基础设施。它们需要支撑业务终点，不能和该终点重复计算为多个用户功能。若要计算独立用户功能率，须另经产品核定目标、入口、前置条件、不可替代的交付终点和跨模块映射，再在同一版本实测。

### 接口请求命中率

运行时按方法与路径模板匹配 {matched} 个操作。将请求证据按同键求交，**{ratio(called, matched)}** 有 HTTP 或 WS 记录。另 {outside} 条追踪键不属于该集合，未计入分子。{success} 项至少一次有 2xx 或 WS 101，{called - success} 项记录中没有这些状态，{matched - called} 项未匹配到请求。只出现非成功状态也可能是预期拒绝。出现成功状态仍可能是空库或错误业务体。

可精确回链的输入断言有 {inputs} 个，其中 {invalids} 个缺参 422 及字段错误，{inputs - invalids} 个空账户 200 及响应容器。以上断言与请求证据有重叠，不叠加计数。全部接口仍需按编号核对非空来源、边界、权限、异常、展示或实际写入结果。

### 工具、技能与模型

按名称和命名空间逐项保留 {sum(groups.values())} 个工具。Ops {groups["OPS"]} 项中 {linked} 个关联运行时接口，其余 {groups["OPS"] - linked} 个是历史工具。管理员目录可见 {visible} 个，隐藏兼容等 {groups["OPS"] - visible - risks["R4"]} 个，R4 {risks["R4"]} 个。另有 Agent {groups["AGENT"]}、Ops MCP {groups["MCP"]}、Agent MCP {groups["AMCP"]}、卖家精灵 {groups["SELLER"]}、桌面 MCP {groups["DESK"]}。名称数量不能解释为独立能力数量。技能 {sum(counts["skill"].values())} 份单列。

- R0 至 R4 各 {"、".join(str(risks["R" + str(i)]) for i in range(5))} 项。R4 的 PASS 仅证明本次拒绝边界，续验模型和界面仍须禁止 Agent 执行。隐藏名须走正式替代路径复核。其余各工具按参数、授权、正反例、业务来源和展示回读分别补证。
- 每个可见工具均须由真实模型在无指定工具名的问题中自主选参，记录意图、版本、参数摘要、业务标识及结果引用。分别观察连续与并行、超时限流、失败反馈、撤权、中断和取消后的持久化。仅验证模型返回文本不够。真实图片及文案需独立打开、下载、核对规格与归属后再复验后续使用。
- 技能检索、MCP 协议、服务可用性与模型理解分别判定。离线模型脚本、模拟窗口、缺密钥和空库响应不能证明真实服务成功。动态新增工具须重新枚举并建立独立 ID。

## 验证等级

|证据|最低可支持的结论|仍需证明|
|---|---|---|
|静态检查|发现声明、依赖、变更或候选匹配|运行可达及用户结果|
|注册检查|运行目录、风险标记或路由匹配|有效输入与实际执行|
|契约测试|指定字段、错误或响应结构有断言|语义、持久化及来源准确|
|Mock 测试|夹具或脚本给定条件下的行为|真实提供商、真实模型判断和真实终端|
|真实集成测试|标明实际运行的组件和环境，临时库仅证本地链路|未参与的外部系统和业务终态|
|真实业务 E2E 测试|用户发起、真实所需服务、来源核对、交付、反馈和持久化均有证据|逐环境复验，禁止以单点结果推及其他路径|

单独标明的计算测试、请求观察、验证台脚本和测试收集只覆盖其字面范围。未定向验证或受阻没有正向结论。

## 跨系统目标逐项终点

|编号与目标|首轮证据边界|下一次实际操作|验收标准|
|---|---|---|---|
{acceptance}

## 环境与异常缺口

|编号|状态|操作|验收标准|
|---|---|---|---|
{pending}

控件逐项绑定真实路由、数据前提和角色，覆盖 2560×1440、1920×1080、1440×900、1366×768、1024×768、768×1024、430×932、390×844、375×812、360×800 和手机横屏。按支持主题检查加载、空、错、成功、长文本、Markdown、图表、弹层、焦点及滚动。浏览器模拟与真机触控、系统键盘和旋转分别存证。对重复候选，只有验证父级、处理函数、权限和下游一致后才可共享用例，所有原 ID 仍需可追踪。

## 复算与维护

从仓库根运行。输入指向保存首轮原始证据的本地审计目录，输出目录可独立指定。生成器仅依赖 Python 3.9 或以上标准库。发布精简材料若未携带首轮原始证据，需在有本地原始快照的环境中复算，不应把内部记录直接上传。

```bash
python3 -B docs/qa-audit/phase2/gaps.py --audit-dir docs/qa-audit --output-dir docs/qa-audit
```

输入为 `evidence/` 的 inventory.csv、tests.csv、http.csv、dispatch.json、totals.json、contracts.csv、diff.csv 及 `tools/` 的 cases.json、results.json。脚本校验 ID、分类计数、交集、工具归属和原始判定，重写本说明及 CSV。快照更新时先复核新增类别、判据和业务终点，维护脚本映射，不能用旧摘要替代新结果。另存复验结果，不在生成文件内直接修改状态。
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit-dir", type=Path, required=True, help="首轮审计目录")
    parser.add_argument("--output-dir", type=Path, required=True, help="输出根目录")
    args = parser.parse_args()
    rows, report = build(args.audit_dir)
    target = args.output_dir / "phase2"
    target.mkdir(parents=True, exist_ok=True)
    with (target / "gaps.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (args.output_dir / "COVERAGE_GAP_PLAN.md").write_text(report, encoding="utf-8")
    print(len(rows), dict(Counter(r["source"] for r in rows)))


if __name__ == "__main__":
    main()
