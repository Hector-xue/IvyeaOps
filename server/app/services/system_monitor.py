"""服务器监控：CPU / 内存 / 磁盘 / 网络快照、systemd 服务状态、进程列表与启停、nginx 访问日志。

原来写在 routers/monitor.py 里，Agent 工具要拿快照只能去调路由函数
（2026-12-08 解耦整改，见 docs/decisions/0062）。路由现在只做 HTTP 一层。
"""
from __future__ import annotations

import os
import re
import logging
import subprocess
import sys
import time
from typing import List, Optional

_WINDOWS = sys.platform.startswith("win")

import psutil
from pydantic import BaseModel

logger = logging.getLogger("ivyea.services.system_monitor")

# Cached last net IO sample for rate calculation.
_net_state = {"ts": 0.0, "sent": 0, "recv": 0}

# Network interfaces to EXCLUDE from aggregation.
# lo/docker/veth/br 不是真实公网流量，腾讯云控制台只统计 eth0。
_NET_EXCLUDE_PREFIXES = ("lo", "docker", "veth", "br-", "virbr", "cni", "flannel", "tun", "tap", "warp", "utun")


class CpuInfo(BaseModel):
    percent: float
    count: int
    load_1m: float
    load_5m: float
    load_15m: float


class MemInfo(BaseModel):
    total: int
    used: int
    available: int
    percent: float            # Linux available-based (reflects real pressure)
    percent_used_raw: float   # (total-free)/total — matches 腾讯云控制台显示口径


class DiskInfo(BaseModel):
    total: int
    used: int
    free: int
    percent: float               # df/psutil: used / (used+avail), excludes reserved
    total_hardware: int          # raw disk capacity from /sys/block/* (matches 腾讯云)
    percent_hardware: float      # used / total_hardware (matches 腾讯云控制台)
    mount: str


class NetInfo(BaseModel):
    bytes_sent_total: int
    bytes_recv_total: int
    bytes_sent_rate: float  # bytes/sec
    bytes_recv_rate: float
    interface: str          # which iface(s) the numbers came from


class Snapshot(BaseModel):
    cpu: CpuInfo
    memory: MemInfo
    disk: DiskInfo
    network: NetInfo
    uptime_seconds: int


class ServiceStatus(BaseModel):
    name: str
    active: bool
    sub_state: Optional[str] = None
    description: str = ""
    category: str = "on-demand"
    impact: str = ""


def _cpu() -> CpuInfo:
    try:
        # POSIX-only: the function doesn't even exist on Windows (AttributeError),
        # which used to 500 the whole /stats endpoint there.
        l1, l5, l15 = os.getloadavg()
    except (OSError, AttributeError):
        l1 = l5 = l15 = 0.0
    # interval=0.2 blocks briefly to give an accurate sample (no more first-call 0%)
    return CpuInfo(
        percent=psutil.cpu_percent(interval=0.2),
        count=psutil.cpu_count(logical=True) or 0,
        load_1m=l1,
        load_5m=l5,
        load_15m=l15,
    )


def _memory() -> MemInfo:
    m = psutil.virtual_memory()
    # percent_used_raw = (total-free)/total, the same definition 腾讯云控制台 uses.
    # m.percent is the Linux "available-based" metric that accounts for reclaimable cache.
    pct_raw = 100.0 * (m.total - m.free) / m.total if m.total else 0.0
    return MemInfo(
        total=m.total,
        used=m.used,
        available=m.available,
        percent=m.percent,
        percent_used_raw=round(pct_raw, 1),
    )


def _default_mount() -> str:
    # "/" on POSIX; the current drive root (e.g. "C:\\") on Windows, where "/"
    # doesn't exist and psutil.disk_usage("/") would raise.
    return os.path.abspath(os.sep)


def _disk(mount: str | None = None) -> DiskInfo:
    mount = mount or _default_mount()
    d = psutil.disk_usage(mount)
    # Find the block device backing this mount, then read raw capacity from
    # /sys/block/<dev>/size (sectors × 512). This is what cloud consoles report.
    total_hw = d.total  # fallback = filesystem total
    try:
        # Resolve mount → device (e.g. /dev/vda1)
        with open("/proc/mounts", "r", encoding="utf-8") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 2 and parts[1] == mount:
                    dev = parts[0]  # e.g. /dev/vda1
                    base = os.path.basename(dev)
                    # Strip trailing digits to find parent disk (vda1 → vda)
                    parent = base.rstrip("0123456789")
                    if parent and parent != base:
                        sys_path = f"/sys/block/{parent}/size"
                        if os.path.isfile(sys_path):
                            with open(sys_path, "r", encoding="utf-8") as sf:
                                sectors = int(sf.read().strip())
                                total_hw = sectors * 512
                    break
    except OSError:
        logger.debug("line.split 失败（旁路，已忽略）", exc_info=True)
    pct_hw = 100.0 * d.used / total_hw if total_hw else d.percent
    return DiskInfo(
        total=d.total,
        used=d.used,
        free=d.free,
        percent=d.percent,
        total_hardware=total_hw,
        percent_hardware=round(pct_hw, 1),
        mount=mount,
    )


def _network() -> NetInfo:
    # Only count real public-facing interfaces — exclude lo/docker/veth/br to
    # match 腾讯云控制台 (which only reports eth0 traffic).
    per = psutil.net_io_counters(pernic=True)
    kept: list[str] = []
    total_sent = 0
    total_recv = 0
    for name, c in per.items():
        if any(name.startswith(p) for p in _NET_EXCLUDE_PREFIXES):
            continue
        kept.append(name)
        total_sent += c.bytes_sent
        total_recv += c.bytes_recv
    iface_label = ",".join(sorted(kept)) or "none"
    now = time.time()
    prev_ts = _net_state["ts"]
    if prev_ts <= 0:
        sent_rate = 0.0
        recv_rate = 0.0
    else:
        dt = max(now - prev_ts, 0.001)
        sent_rate = max(0.0, (total_sent - _net_state["sent"]) / dt)
        recv_rate = max(0.0, (total_recv - _net_state["recv"]) / dt)
    _net_state.update(ts=now, sent=total_sent, recv=total_recv)
    return NetInfo(
        bytes_sent_total=total_sent,
        bytes_recv_total=total_recv,
        bytes_sent_rate=sent_rate,
        bytes_recv_rate=recv_rate,
        interface=iface_label,
    )


def snapshot() -> Snapshot:
    return Snapshot(
        cpu=_cpu(),
        memory=_memory(),
        disk=_disk(),
        network=_network(),
        uptime_seconds=int(time.time() - psutil.boot_time()),
    )


# ── 服务状态 ────────────────────────────────────────────────────────────────
#
# 以前这里是一张写死的名单，而且是维护者自己那台服务器的名单（xray、hysteria、
# warp…）。开源出去别人装上，满屏都是红的「inactive」；品牌改名时又把
# `ops-hub` 批量替换成了 `IvyeaOps` —— systemd 里根本没有这个单元，于是监控页
# 一直说 IvyeaOps 自己「没在运行」，旁边还挂着一个会去启动不存在服务的按钮。
#
# 现在：候选名单 = 本项目自己的服务 + 常见的周边服务 + 用户用环境变量追加的，
# **只展示这台机器上真实存在（LoadState=loaded）的单元**，一次 systemctl 调用
# 查完。不存在的不显示，存在但停着的照实显示。

# 本项目自己的服务：永远排在最前面。
_CORE_SERVICES = ["ivyea-ops", "ivyea-agent", "nginx", "ttyd"]

# 常见的周边服务：机器上装了才会出现。
_OPTIONAL_SERVICES = [
    "xray",
    "hysteria-server",
    "feishu-codex-relay",
    "warp-svc",
    "pm2-root",
    "hermes-dashboard",
    "agents-ui",
]

_SERVICE_NAME_RE = re.compile(r"^[A-Za-z0-9@_.:-]{1,128}$")

_SERVICE_CATALOG: dict[str, tuple[str, str, str]] = {
    "ivyea-ops": ("IvyeaOps 后端与网页（就是你正在用的这个控制台）", "critical", "停止后本控制台不可用"),
    "ivyea-agent": ("IvyeaAgent 服务：任务台、知识库和各板块的 AI 能力", "critical", "停止后所有 AI 功能不可用"),
    "nginx": ("公网入口与 HTTPS 反向代理", "critical", "停止后所有网页与接口都无法访问"),
    "ttyd": ("网页终端服务（/terminal 页面）", "on-demand", "网页终端不可用，SSH 不受影响"),
    "xray": ("Xray 代理服务", "optional", "对应代理不可用，不影响 IvyeaOps"),
    "hysteria-server": ("Hysteria 代理服务（UDP）", "optional", "对应代理不可用，不影响 IvyeaOps"),
    "feishu-codex-relay": ("飞书消息与 AI 会话中继", "on-demand", "飞书侧 AI 对话和转发停止"),
    "warp-svc": ("Cloudflare WARP 出站代理", "optional", "WARP 出站链路不可用，通常不影响核心服务"),
    "pm2-root": ("PM2 托管的 Node 应用", "on-demand", "PM2 托管的应用可能停止"),
    "hermes-dashboard": ("Hermes 仪表盘", "on-demand", "Hermes 仪表盘不可访问"),
    "agents-ui": ("Agents 网页界面", "on-demand", "对应网页界面不可用"),
}


def _candidate_services() -> list[str]:
    """候选服务名，去重保序。``IVYEA_OPS_MONITOR_SERVICES`` 用逗号追加。"""
    extra = [x.strip() for x in os.environ.get("IVYEA_OPS_MONITOR_SERVICES", "").split(",")]
    out: list[str] = []
    for name in _CORE_SERVICES + _OPTIONAL_SERVICES + extra:
        if name and _SERVICE_NAME_RE.match(name) and name not in out:
            out.append(name)
    return out


def _query_units(names: list[str]) -> dict[str, tuple[str, str]]:
    """一次 ``systemctl show`` 查完所有候选，返回 {name: (load_state, active_state)}。

    systemctl 对不存在的单元也会回一段 LoadState=not-found，不会报错退出；
    段与段之间以空行分隔，顺序与传入顺序一致，但这里按 Id 回填，不依赖顺序。
    """
    from app.core import proc as _proc
    r = _proc.run(   # audit=False：面板每 10 秒刷一次，记了只会淹掉真正的操作
        ["systemctl", "show", "-p", "Id", "-p", "LoadState", "-p", "ActiveState", "--",
         *[f"{n}.service" for n in names]],
        audit=False, capture_output=True, text=True, timeout=5,
    )
    result: dict[str, tuple[str, str]] = {}
    for block in (r.stdout or "").split("\n\n"):
        fields = dict(line.split("=", 1) for line in block.strip().splitlines() if "=" in line)
        unit = fields.get("Id", "")
        if unit.endswith(".service"):
            result[unit[: -len(".service")]] = (fields.get("LoadState", ""), fields.get("ActiveState", ""))
    return result


def list_services() -> List[ServiceStatus]:
    # systemd is Linux-only — on Windows return empty instead of a list of
    # bogus "error" rows, so the panel shows "无" rather than all-red.
    if _WINDOWS:
        return []
    names = _candidate_services()
    try:
        units = _query_units(names)
    except Exception as e:   # systemctl 不在 / 超时：整块报一次错，而不是一排红
        logger.warning("systemctl show failed: %s", e)
        return []
    out: List[ServiceStatus] = []
    for name in names:
        load_state, active_state = units.get(name, ("", ""))
        if load_state != "loaded":
            continue   # 这台机器上没有这个服务 —— 不显示，而不是显示成"异常"
        description, category, impact = _SERVICE_CATALOG.get(
            name,
            ("系统服务", "on-demand", "影响未登记，操作前请确认依赖关系"),
        )
        out.append(
            ServiceStatus(
                name=name,
                active=active_state == "active",
                sub_state=active_state or "unknown",
                description=description,
                category=category,
                impact=impact,
            )
        )
    return out


def tail_access_log(n: int = 20) -> dict:
    """Tail nginx access log (most recent N lines)."""
    n = max(1, min(200, n))
    if _WINDOWS:
        return {"lines": [], "note": "nginx 访问日志为 Linux 部署专用，Windows 不适用。"}
    try:
        from app.core import proc as _proc
        r = _proc.run(   # audit=False：同上，只读且高频
            ["tail", "-n", str(n), "/var/log/nginx/access.log"], audit=False,
            capture_output=True,
            text=True,
            timeout=2,
        )
        return {"lines": r.stdout.splitlines()}
    except Exception as e:
        return {"lines": [], "error": str(e)}


# ─── Process Management ───────────────────────────────────────────────────────

# Category: "critical" = must run, "on-demand" = only when needed, "optional" = safe to close
# Each entry: (description, category, impact_if_stopped)
_PROC_CATALOG: dict[str, tuple[str, str, str]] = {
    # ── 必须运行 ──
    "systemd": ("系统初始化守护进程", "critical", "系统崩溃"),
    "sshd": ("SSH远程登录服务", "critical", "无法远程连接服务器"),
    "nginx": ("Web反向代理服务器", "critical", "所有网站和API不可访问"),
    "crond": ("定时任务调度器", "critical", "所有cron定时任务停止执行"),
    "rsyslogd": ("系统日志服务", "critical", "无法记录系统日志"),
    "NetworkManager": ("网络管理服务", "critical", "网络断开"),
    "systemd-journald": ("Systemd日志服务", "critical", "journalctl无法使用"),
    "systemd-logind": ("用户登录管理", "critical", "无法登录"),
    "systemd-udevd": ("设备管理守护进程", "critical", "设备无法识别"),
    "dbus-broker": ("进程间通信总线", "critical", "系统服务间通信中断"),
    "agetty": ("终端登录管理", "critical", "控制台无法登录"),
    "chronyd": ("NTP时间同步", "critical", "系统时间不准确"),
    "iscsid": ("iSCSI存储服务", "critical", "云盘可能断开"),
    "IvyeaOps": ("运维控制台后端", "critical", "当前管理面板不可用"),
    # ── 按需运行 ──
    "hermes": ("Hermes AI助手主进程", "on-demand", "AI对话/飞书机器人停止，不影响网站"),
    "agy": ("Antigravity AI终端", "on-demand", "Antigravity CLI 操作停止"),
    "python": ("Hermes/IvyeaOps Python进程", "on-demand", "对应服务停止"),
    "tsserver": ("TypeScript语言服务器", "on-demand", "代码补全/检查停止，省~150MB/个"),
    "pyright": ("Python语言服务器", "on-demand", "Python代码检查停止，省~60MB"),
    "lark-cli": ("飞书CLI(消息转发)", "on-demand", "飞书消息转发停止"),
    "ttyd": ("Web终端服务", "on-demand", "网页终端不可用，SSH不受影响"),
    "kiro-gateway": ("Kiro Gateway API代理", "on-demand", "本地AI API代理不可用"),
    "feishu-codex-relay": ("飞书Codex中继", "on-demand", "飞书AI对话停止"),
    "agents-ui": ("Claude Code UI", "on-demand", "Web版Claude Code不可用"),
    "postgresql": ("PostgreSQL数据库", "on-demand", "依赖它的应用不可用"),
    "pm2": ("PM2进程管理器", "on-demand", "PM2管理的应用全部停止"),
    # ── 可关闭(省内存) ──
    "warp-svc": ("Cloudflare WARP VPN", "optional", "WARP代理不可用，其他代理不受影响。省~199MB"),
    "YDService": ("腾讯云主机安全(云镜)", "optional", "失去入侵检测，安全风险低。省~61MB"),
    "YDLive": ("腾讯云安全实时防护", "optional", "失去实时防护。省~9MB"),
    "barad_agent": ("腾讯云监控Agent", "optional", "腾讯云控制台看不到监控数据。省~25MB"),
    "sgagent": ("腾讯云星网Agent", "optional", "腾讯云内部通信停止。省~3MB"),
    "tat_agent": ("腾讯云自动化助手", "optional", "无法从控制台远程执行命令。省~7MB"),
    "xray": ("Xray代理服务", "optional", "Xray协议代理不可用，Hysteria不受影响"),
    "hysteria": ("Hysteria代理服务", "optional", "Hysteria协议代理不可用，Xray不受影响"),
    "kiro-cli": ("Kiro CLI AI助手", "optional", "当前AI会话结束"),
    "bun": ("Bun运行时", "optional", "Bun 脚本/服务停止"),
    "upower": ("电源管理守护进程", "optional", "服务器不需要电源管理。省~2MB"),
    "rtkit-daemon": ("实时调度策略服务", "optional", "音频优先级调度停止，服务器无影响"),
    "gssproxy": ("GSSAPI代理", "optional", "Kerberos认证停止，通常不需要"),
    "auditd": ("安全审计服务", "optional", "停止安全审计日志，省少量内存"),
}

# Processes that must NEVER be killed.
_PROTECTED_PROCS = {"systemd", "init", "sshd", "kthreadd", "kworker", "ksoftirqd",
                    "migration", "rcu_sched", "rcu_bh", "watchdog"}


def _match_catalog(name: str, cmdline: str) -> tuple[str, str, str]:
    """Match process to catalog entry. Returns (desc, category, impact)."""
    # Exact match
    if name in _PROC_CATALOG:
        return _PROC_CATALOG[name]
    # Match by cmdline keywords
    cmd_lower = cmdline.lower()
    for key, val in _PROC_CATALOG.items():
        if key.lower() in cmd_lower:
            return val
    # Defaults by name pattern
    if name in _PROTECTED_PROCS or name.startswith(("systemd", "kworker")):
        return ("系统内核/守护进程", "critical", "系统不稳定")
    return ("系统进程", "critical", "未知影响，建议不要关闭")


# Cmdline-based identification for processes that share the same binary name.
# Each entry: (cmdline_keyword, display_name, description, category, impact)
_CMDLINE_IDENTIFY: list[tuple[str, str, str, str, str]] = [
    ("tsserver.js --useInferredProject", "tsserver(全量)", "TypeScript全量语言服务", "on-demand", "代码补全停止，省~208MB"),
    ("tsserver.js --serverMode", "tsserver(轻量)", "TypeScript部分语义检查", "on-demand", "代码检查停止，省~54MB"),
    ("typingsInstaller.js", "TS类型安装器", "TypeScript类型自动下载", "on-demand", "类型安装停止，省~21MB"),
    ("typescript-language-server", "TS-LSP入口", "TypeScript语言服务入口", "on-demand", "TS补全停止，省~18MB"),
    ("pyright-langserver", "Pyright-LSP", "Python语言服务(代码检查)", "on-demand", "Python补全停止，省~60MB"),
    ("hermes_cli.main gateway", "Hermes网关", "Hermes AI请求网关", "on-demand", "AI对话停止"),
    ("hermes dashboard", "Hermes仪表盘", "Hermes Web仪表盘", "on-demand", "仪表盘不可用，省~121MB"),
    # Substring match against `ps` cmdline; "/bin/hermes" catches both
    # /usr/local/bin/hermes and ~/.local/bin/hermes without needing config.
    ("/bin/hermes", "Hermes主进程", "Hermes AI助手核心", "on-demand", "所有Hermes功能停止"),
    ("/bin/agy", "Antigravity", "Antigravity AI助手", "on-demand", "Antigravity功能停止"),
    ("feishu-codex-relay/relay.js", "飞书中继(node)", "飞书消息转发服务", "on-demand", "飞书AI对话停止"),
    ("dist-server/server/index.js", "Claude Code UI", "Web版Claude Code界面", "on-demand", "Web AI界面不可用"),
    ("lark-cli", "飞书CLI", "飞书命令行工具", "on-demand", "飞书消息转发停止"),
    ("web-terminal/server.cjs", "Web终端插件", "Claude Code UI终端", "on-demand", "Web终端不可用"),
    ("main.py --port", "Kiro Gateway", "本地AI API代理", "on-demand", "AI API代理不可用"),
    ("uvicorn", "IvyeaOps后端", "运维面板API服务", "critical", "当前管理面板不可用"),
    ("kiro-cli-chat acp", "Kiro(AI引擎)", "Kiro CLI AI推理进程", "optional", "当前AI会话结束"),
    ("kiro-cli-chat chat", "Kiro(会话)", "Kiro CLI 会话管理", "optional", "当前AI会话结束"),
    ("kiro-cli/bun", "Kiro(TUI)", "Kiro CLI 终端界面", "optional", "Kiro界面关闭"),
]


class ProcessInfo(BaseModel):
    pid: int
    name: str
    status: str
    cpu_percent: float
    memory_percent: float
    memory_mb: float
    cpu_time: float
    description: str
    category: str       # critical / on-demand / optional
    impact: str         # what happens if stopped
    can_stop: bool
    username: str
    service: Optional[str] = None  # systemd service name if applicable


# Map known process names/cmdline patterns to their systemd service.
_PROC_TO_SERVICE: dict[str, str] = {
    "warp-svc": "warp-svc",
    "nginx": "nginx",
    "hysteria": "hysteria-server",
    "xray": "xray",
    "ttyd": "ttyd",
    "YDService": "YDService",
    "YDLive": "YDLive",
    "barad_agent": "barad_agent",
    "sgagent": "sgagent",
    "tat_agent": "tat_agent",
    "postmaster": "postgresql",
    "hermes dashboard": "hermes-dashboard",
    "agents-ui": "agents-ui",
    "feishu-codex-relay": "feishu-codex-relay",
    "kiro-gateway": "kiro-gateway",
}


def list_processes() -> List[ProcessInfo]:
    """List all system processes with category/impact info."""
    procs: List[ProcessInfo] = []
    for p in psutil.process_iter(["pid", "name", "status", "cpu_percent",
                                   "memory_percent", "cpu_times", "username",
                                   "memory_info", "cmdline"]):
        try:
            info = p.info
            name = info["name"] or ""
            pid = info["pid"]
            if pid == 0 or name.startswith("["):
                continue
            cpu_t = info.get("cpu_times")
            cpu_time = (cpu_t.user + cpu_t.system) if cpu_t else 0.0
            cmdline = " ".join(info.get("cmdline") or [])
            mem_info = info.get("memory_info")
            mem_mb = round((mem_info.rss / 1024 / 1024), 1) if mem_info else 0.0

            # Try cmdline-based identification first (more specific)
            display_name = name
            desc, category, impact = "", "", ""
            for keyword, dname, ddesc, dcat, dimpact in _CMDLINE_IDENTIFY:
                if keyword in cmdline:
                    display_name = dname
                    desc, category, impact = ddesc, dcat, dimpact
                    break

            if not desc:
                # Fall back to catalog
                if name in _PROC_CATALOG:
                    desc, category, impact = _PROC_CATALOG[name]
                else:
                    # Match by cmdline keywords in catalog
                    for key, val in _PROC_CATALOG.items():
                        if key.lower() in cmdline.lower():
                            desc, category, impact = val
                            break
                    if not desc:
                        if name in _PROTECTED_PROCS or name.startswith(("systemd", "kworker")):
                            desc, category, impact = "系统内核/守护进程", "critical", "系统不稳定"
                        else:
                            desc, category, impact = "系统进程", "critical", "未知影响，建议不要关闭"

            can_stop = (pid != 1 and category != "critical" and
                        name not in _PROTECTED_PROCS)

            # Determine associated systemd service
            service = None
            for key, svc in _PROC_TO_SERVICE.items():
                if key in name or key in cmdline:
                    service = svc
                    break

            procs.append(ProcessInfo(
                pid=pid,
                name=display_name,
                status=info.get("status", "unknown") or "unknown",
                cpu_percent=info.get("cpu_percent", 0.0) or 0.0,
                memory_percent=round(info.get("memory_percent", 0.0) or 0.0, 1),
                memory_mb=mem_mb,
                cpu_time=round(cpu_time, 1),
                description=desc,
                category=category,
                impact=impact,
                can_stop=can_stop,
                username=info.get("username", "") or "",
                service=service,
            ))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    # Sort: category priority (optional first for easy action), then by memory desc
    cat_order = {"optional": 0, "on-demand": 1, "critical": 2}
    running_states = {"running", "sleeping", "disk-sleep"}
    procs.sort(key=lambda p: (
        0 if p.status in running_states else 1,
        cat_order.get(p.category, 2),
        -p.memory_mb,
    ))
    return procs


def stop_process(pid: Optional[int] = None, service: Optional[str] = None) -> dict:
    """Stop a process by PID or a systemd service by name."""
    if service and not _SERVICE_NAME_RE.match(service):
        return {"ok": False, "error": "服务名不合法"}
    if service:
        try:
            from app.core import proc as _proc
            r = _proc.run(
                ["systemctl", "stop", f"{service}.service"],
                capture_output=True, text=True, timeout=10,
                audit_module="server", audit_action="service.stop",
            )
            if r.returncode != 0:
                return {"ok": False, "error": r.stderr.strip() or "stop failed"}
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    if pid:
        try:
            proc = psutil.Process(pid)
            name = proc.name()
            if name in _PROTECTED_PROCS or pid == 1:
                return {"ok": False, "error": "不允许停止关键系统进程"}
            proc.terminate()
            return {"ok": True}
        except psutil.NoSuchProcess:
            return {"ok": False, "error": "进程不存在"}
        except psutil.AccessDenied:
            return {"ok": False, "error": "权限不足"}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    return {"ok": False, "error": "需要提供 pid 或 service"}


def start_process(service: Optional[str] = None) -> dict:
    """Start a systemd service by name."""
    if not service:
        return {"ok": False, "error": "只能启动 systemd 服务，需提供 service 名称"}
    if not _SERVICE_NAME_RE.match(service):
        return {"ok": False, "error": "服务名不合法"}
    try:
        r = subprocess.run(
            ["systemctl", "start", f"{service}.service"],
            capture_output=True, text=True, timeout=10,
        )
        if r.returncode != 0:
            return {"ok": False, "error": r.stderr.strip() or "start failed"}
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}


