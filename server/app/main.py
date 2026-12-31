"""IvyeaOps FastAPI backend entry point."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import mimetypes
import os
import time
from contextlib import asynccontextmanager

# Central logging config lives in app.core.obs: level + format + 落盘 + request_id。
# 级别用 IVYEA_OPS_LOG_LEVEL 覆盖，落盘用 IVYEA_OPS_LOG_FILE=0 关掉。
from app.core import writer
from app.core.config import settings
from app.core.obs import configure_logging  # noqa: E402

if __name__ == "__main__":
    writer.reserve(settings.data_dir)

configure_logging()

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core import obs
from app.core.errors import ContractError, ServiceError
from app.core.security import require_admin, require_module
from app.core.skill_paths import (
    SKILLS_ROOT,
    ensure_studio_dirs,
    studio_paths_summary,
)
from app.routers import ad_audit, amazon, auth, brain, health, ivyea_agent, monitor, skill, terminal
from app.routers import cockpit as cockpit_router
from app.routers import store_insights as store_insights_router
from app.routers import asin as asin_router
from app.routers import inbox as inbox_router
from app.routers import preview as preview_router
from app.routers import media as media_router
from app.routers import bots as bots_router
from app.routers import digital as digital_router
from app.routers import bot_hooks as bot_hooks_router
from app.routers import connections as connections_router
from app.routers import mail as mail_router
from app.routers import automation as automation_router
from app.routers import bi as bi_router
from app.routers import listing as listing_router
from app.routers import image_translate as image_translate_router
from app.routers import shopping as shopping_router
from app.routers import market as market_router
from app.routers import playbook as playbook_router
from app.routers import home as home_router
from app.routers import schedules as schedules_router
from app.routers import assistant as assistant_router
from app.routers import help as help_router
from app.routers import hub_settings as hub_settings_router
from app.routers import global_agent as global_agent_router
from app.routers import data_sources as data_sources_router
from app.routers import companion
from app.routers import desk as desk_router
from app.routers import projects as projects_router
from app.routers import git as git_router
from app.routers import setup as setup_router
from app.routers import deep_analysis as deep_analysis_router
from app.routers import selection as selection_router
from app.routers import insight as insight_router
from app.routers import skill_tools as skill_tools_router
from app.routers import autofix as autofix_router
from app.routers import lingxing as lingxing_router
from app.routers import skill_market as skill_market_router
from app.routers import notify as notify_router
from app.routers import mcp_server as mcp_server_router
from app.routers import mcp_tokens as mcp_tokens_router
from app.agents.router import api_router as agents_api_router, ws_router as agents_ws_router

logger = logging.getLogger("ivyea.main")


# Methods that can mutate state; anything not in this set is exempt from the
# Origin check (GET/HEAD/OPTIONS are considered safe per RFC 9110 §9.2.1).
_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    with writer.serving(settings.data_dir):
        async with _startup(app):
            yield


@asynccontextmanager
async def _startup(app: FastAPI):
    from app.services import report_history
    report_history.protect_existing(settings.data_dir)
    from app.core import risk_audit
    risk_audit.recover(settings.data_dir)

    # 测试里把后台任务关掉。它们（探活各 agent 二进制、起终端采集、拉起几个
    # 调度循环）跟被测逻辑无关，却占掉每个测试 setup 的大半时间 —— app/tests 有
    # 224 个测试，每个都完整跑一遍 lifespan。**建表仍然照做**，否则测试会撞
    # "no such table"。
    skip_bg = os.environ.get("IVYEA_OPS_SKIP_STARTUP_TASKS", "").lower() in {"1", "true", "yes"}

    # 在首次模型配置写盘前初始化统一审计库，已经迁移过的安装也会建表。
    from app.core import settings_migrate
    settings_migrate.run()
    from app.services import shopping_storage
    shopping_storage.recover()

    # Rebuild runner-side config from the authoritative IvyeaOps settings on
    # every boot. This is required on a fresh Windows installation where the
    # key may already exist in hub settings but ~/.hermes/config.yaml has not
    # yet been created for that OS user.
    try:
        from app.core import hub_settings as _hub_settings
        from app.services.hermes_config_sync import on_settings_saved as _sync_runner_settings
        _sync_runner_settings(_hub_settings.load())
    except Exception as e:
        logger.warning("runner settings sync skipped: %s", e)

    # Skill Studio directories: we provision our own state dir
    # (~/.hermes/skill-studio/) but intentionally NEVER touch SKILLS_ROOT —
    # that's Hermes' territory. If it doesn't exist we just warn; the Skill
    # Studio API will surface a clear error on first call.
    ensure_studio_dirs()
    if not SKILLS_ROOT.exists():
        logger.warning("skills root missing: %s", SKILLS_ROOT)
    for key, value in studio_paths_summary().items():
        logger.info("%s: %s", key, value)

    # Best-effort: sweep expired trash entries on startup. Failure here must
    # never block the server from coming up — the API will retry on demand.
    try:
        from app.services.trash import purge_expired
        purged = purge_expired()
        if purged:
            logger.info("purged %s expired trash entries", purged)
    except Exception as e:
        logger.warning("trash purge skipped: %s", e)

    # Best-effort: 把 Skill 中心的技能库挂给 IvyeaAgent（见 services/agent_skills.py），
    # 任务台才匹配得到这些技能。**是挂目录不是复制**，Skill 中心里改完立即生效。
    # 幂等；失败绝不能拦住启动 —— 大不了这轮少几个可匹配的技能。
    try:
        from app.services.agent_skills import register_roots
        res = register_roots()
        logger.info("skill roots → agent: %s (changed=%s)",
                    ", ".join(res.get("roots") or []) or "(none)", res.get("changed"))
    except Exception as e:
        logger.warning("skill roots mount skipped: %s", e)

    # Best-effort: sweep expired ASIN audit artifacts (30-day retention).
    try:
        from app.services.asin_audit import sweep_expired as _sweep_audits
        n = _sweep_audits()
        if n:
            logger.info("purged %s expired audit dirs", n)
    except Exception as e:
        logger.warning("audit sweep skipped: %s", e)

    # 选品评估：上次进程里没跑完的任务（协程已经不在了）标成失败，免得界面永远转圈。
    try:
        from app.services.selection.engine import sweep_interrupted as _sweep_selection
        n = _sweep_selection()
        if n:
            logger.warning("marked %s interrupted selection jobs as failed", n)
    except Exception as e:
        logger.warning("selection sweep skipped: %s", e)

    # 统一报告任务（市场调研 / 打法推荐 / 深度分析）：同上，没跑完的标成失败。
    try:
        from app.services.insight.jobs import sweep_interrupted as _sweep_insight
        n = _sweep_insight()
        if n:
            logger.warning("marked %s interrupted insight jobs as failed", n)
    except Exception as e:
        logger.warning("insight sweep skipped: %s", e)

    # Bot 的定时类活（定时触发器 / 巡视 / 任务来源）登记进统一调度：测试里也要登记，「立即跑」才找得到人。
    try:
        from app.services.bots import home as _bot_home, patrol as _bot_patrol, sources as _bot_sources
        from app.services.bots import triggers as _bot_trig
        _bot_trig.register()          # 定时触发器
        _bot_patrol.register()        # 巡视
        _bot_sources.register()       # 任务来源轮询 + 做完写回 issue / 多维表格
        _bot_home.register()          # 每个 Bot 的「家」会话：系统提示带分身说明和它记下的
    except Exception as e:
        logger.warning("bot jobs register skipped: %s", e)

    _bot_watchers = []
    # Bot 工作单：上次没跑完的卡放回待执行；后台任务开着时接着跑（测试里不起，免得去调真的智能体）。
    try:
        from app.services.bots import scheduler as _bot_scheduler
        _bot_resume = _bot_scheduler.recover()
        if _bot_resume and not skip_bg:
            for _mid in _bot_resume:
                _bot_scheduler.ensure_loop(_mid)
            logger.warning("resumed %s bot missions", len(_bot_resume))
        if not skip_bg:
            from app.services.bots import resume as _bot_resume_mod, state as _bot_state, triggers as _bot_triggers
            _bot_triggers.start()
            _bot_watchers.append(_bot_state.spawn(_bot_resume_mod.loop()))  # 撞额度在等重置的卡：到点自动接着做
            from app.services.bots import ci as _bot_ci
            _bot_watchers.append(_bot_state.spawn(_bot_ci.loop()))          # Bot 开的 PR：盯检查，没过把日志带回卡片
    except Exception as e:
        logger.warning("bot mission recovery skipped: %s", e)

    # Rescue ghost "running" jobs left behind by a prior crash/restart:
    # _live_jobs is empty on boot, so anything status=running on disk is stale.
    try:
        from app.services.asin_audit import sweep_stale_running
        n = sweep_stale_running()
        if n:
            logger.warning("marked %s stale running jobs as failed", n)
    except Exception as e:
        logger.warning("stale running sweep skipped: %s", e)

    # Same pair of sweeps for ad-audit jobs.
    try:
        from app.services.ad_audit import sweep_expired as _sweep_ad
        n = _sweep_ad()
        if n:
            logger.info("purged %s expired ad-audit dirs", n)
    except Exception as e:
        logger.warning("ad-audit expired sweep skipped: %s", e)

    try:
        from app.services.ad_audit import sweep_stale_running as _sweep_ad_stale
        n = _sweep_ad_stale()
        if n:
            logger.warning("marked %s stale ad-audit jobs as failed", n)
    except Exception as e:
        logger.warning("ad-audit stale sweep skipped: %s", e)

    # Best-effort: when IvyeaOps boots on a new version, refresh the bundled
    # IvyeaAgent once in the background so the two stay in sync (skipped for
    # editable/source installs and when auto-start is off).
    if not skip_bg:
        try:
            from app.services.ivyea_agent_service import maybe_sync_agent_on_upgrade
            maybe_sync_agent_on_upgrade()
        except Exception as e:
            logger.warning("agent auto-sync skipped: %s", e)

    # Market research history DB.
    try:
        from app.services.market_research import init_history_db as _init_market_hist
        _init_market_hist()
        logger.info("market history DB ready")
    except Exception as e:
        logger.warning("market history DB init skipped: %s", e)

    # Agents native backend: ensure its metadata tables exist (no-op against
    # the live ~/.agents/auth.db the old Node service shared).
    try:
        from app.agents.db import init_db as _init_agents_db
        _init_agents_db()
        logger.info("agents DB ready")
    except Exception as e:
        logger.warning("agents DB init skipped: %s", e)

    # Launch-playbook history DB.
    try:
        from app.services.playbook_report import init_history_db as _init_playbook_hist
        _init_playbook_hist()
        logger.info("playbook history DB ready")
    except Exception as e:
        logger.warning("playbook history DB init skipped: %s", e)

    # Home monitor (watchlist + snapshots) DB.
    try:
        from app.services.watchlist import store as _watch_store
        _watch_store.init_db()
        logger.info("home monitor DB ready")
    except Exception as e:
        logger.warning("home monitor DB init skipped: %s", e)

    # Registered-users DB (multi-user mode).
    try:
        from app.core import users as users_service
        users_service.init_db()
        logger.info("users DB ready")
    except Exception as e:
        logger.warning("users DB init skipped: %s", e)

    # 对外 MCP 的令牌表。
    try:
        from app.services import mcp_tokens as _mcp_tokens
        _mcp_tokens.init_db()
        logger.info("MCP tokens DB ready")
    except Exception as e:
        logger.warning("MCP tokens DB init skipped: %s", e)

    # 任务账本 + 开机自愈。被上一次重启打断的任务：可重入的重新排队，不可重入的
    # 标成 orphaned 留在列表里等人处理 —— **绝不静默改成 failed**，
    # 那会让用户以为任务是自己跑挂的。
    try:
        from app.core import jobs
        jobs.init_db()
        healed = jobs.recover_orphans()
        jobs.purge(older_than_days=30)
        logger.info("jobs DB ready（重排队 %d、孤儿 %d）",
                    healed["requeued"], healed["orphaned"])
    except Exception as e:
        logger.warning("jobs DB init skipped: %s", e)

    # Brain chat/upload metadata DB is local SQLite; initialize eagerly so
    # schema problems are visible at boot, while keeping the service lightweight.
    try:
        from app.services.brain_chat_service import init_db as _init_brain_chat
        _init_brain_chat()
        logger.info("brain chat DB ready")
    except Exception as e:
        logger.warning("brain chat DB init skipped: %s", e)

    # Multi-agent hub: schema + agent discovery + PTY reaper.  All best-effort
    # so a misconfigured agent (e.g. missing binary) never blocks server boot.
    try:
        from app.services import agent_session_service as _agent_db
        from app.services import agent_registry as _agent_reg
        from app.services.pty_manager import manager as _pty_mgr

        _agent_db.init_db()
        # 任务台的会话索引（归属 / 工作区 / 自定义标题）；正文仍在 agent 那边。
        from app.services import console_sessions as _console_sessions
        _console_sessions.init_db()
        from app.services import schedules as _schedules
        _schedules.init_db()
        _schedules.recover_interrupted()
        _schedules.bind_loop(asyncio.get_running_loop())
        if not skip_bg:
            agents = _agent_reg.discover_agents()
            ok = sum(1 for a in agents if a.get("enabled"))
            logger.info("agent registry: %s/%s enabled", ok, len(agents))
            _pty_mgr.start_background_tasks()
    except Exception as e:
        logger.warning("agent hub init skipped: %s", e)

    logger.info("starting on %s:%s", settings.host, settings.port)
    logger.info("data dir: %s", settings.data_dir)
    logger.info("dev_mode: %s", settings.dev_mode)

    # Terminal subsystem: live multi-terminal session manager.
    #
    # 「会话内容快照」连同它每 5 分钟一次的后台自动采集已于 2026-08-17 移除 ——
    # 终端会话的留存归「外部智能体」板块管，这里再存一份 tmux 面板截图既重复又没人看。
    try:
        from app.services import terminal_service
        terminal_service.init_live_sessions()
        logger.info("live terminal sessions ready")
    except Exception as e:
        logger.warning("live terminal init skipped: %s", e)

    # systemd integration: announce READY and start the watchdog ping
    # loop. Both are no-ops when running outside systemd (NOTIFY_SOCKET
    # / WATCHDOG_USEC absent), so dev workflows are unaffected.
    from app.services.watchdog import notify_ready, notify_status, watchdog_loop
    notify_ready()
    notify_status("ready")
    _watchdog_task = None if skip_bg else asyncio.create_task(watchdog_loop(), name="sd-watchdog")

    # Home market-traffic daily recorder: wakes every 30 min and records a
    # daily point for each tracked baseline / watched ASIN that lacks one.
    # Best-effort, never blocks boot or shutdown.
    async def _market_daily_loop():
        while True:
            try:
                from app.services.watchlist.market import run_due_recordings
                summary = await run_due_recordings()
                if summary.get("recorded_market") or summary.get("recorded_asin"):
                    logger.info("market recorder: %s", summary)
            except Exception as e:
                logger.warning("market recorder error: %s", e)
            await asyncio.sleep(1800)

    _market_task = None if skip_bg else asyncio.create_task(_market_daily_loop(), name="market-recorder")

    # Token-usage archiver: snapshot each tool's token data into IvyeaOps's own
    # DB once a day so history survives even after a tool is uninstalled.
    # Runs once shortly after boot, then every 24h. Best-effort.
    try:
        from app.services import token_archive
        token_archive.init_db()
        logger.info("token archive DB ready")
    except Exception as e:
        logger.warning("token archive init skipped: %s", e)

    try:
        from app.services import lingxing_service
        lingxing_service.init_db()
        logger.info("lingxing audit DB ready")
    except Exception as e:
        logger.warning("lingxing audit init skipped: %s", e)

    async def _token_archive_loop():
        # 先预热 Token 面板的会话文件缓存（冷读一遍 ~10 秒，放后台线程），之后归档和接口都只读增量。
        await asyncio.sleep(15)
        try:
            from app.services.token_usage import warm_token_cache
            await asyncio.to_thread(warm_token_cache)
        except Exception as e:
            logger.warning("token cache warm-up error: %s", e)
        await asyncio.sleep(105)  # let boot settle before first snapshot
        while True:
            try:
                from app.services import token_archive
                summary = await asyncio.to_thread(token_archive.archive_run, 7)
                logger.info("token archive: %s", summary)
            except Exception as e:
                logger.warning("token archive error: %s", e)
            await asyncio.sleep(86400)  # daily

    _archive_task = None if skip_bg else asyncio.create_task(_token_archive_loop(), name="token-archiver")

    # 驾驶舱预热（gated by cockpit_sync_enabled，默认关）。广告看板冷启动实测
    # 24.7 秒/天/9店，页面直连没法用，只能后台把缓存灌满。
    try:
        from app.services.cockpit_sync import scheduler_loop as _cockpit_loop
        _cockpit_task = None if skip_bg else asyncio.create_task(_cockpit_loop(), name="cockpit-sync")
    except Exception as e:
        _cockpit_task = None
        logger.warning("cockpit sync scheduler skipped: %s", e)

    # 经营分析数据仓同步（gated by bi_sync_enabled，默认关 —— 领星产品表现接口的令牌桶
    # 是整个账号共享的，后台拉数要用户点头）。
    try:
        from app.services.bi.sync import scheduler_loop as _bi_loop
        _bi_task = None if skip_bg else asyncio.create_task(_bi_loop(), name="bi-sync")
    except Exception as e:
        _bi_task = None
        logger.warning("bi sync scheduler skipped: %s", e)

    # 否词周清理（自动化页唯一会写的环节）：每周一 10 点，启用时才跑。
    try:
        from app.services.automation import scheduler_loop as _auto_loop
        _automation_task = None if skip_bg else asyncio.create_task(_auto_loop(), name="automation")
    except Exception as e:
        _automation_task = None
        logger.warning("automation scheduler skipped: %s", e)

    # 买家来信：没配邮箱 / 没打开时每分钟看一眼配置，不出网。
    try:
        from app.services.mail_service import scheduler_loop as _mail_loop
        _mail_task = None if skip_bg else asyncio.create_task(_mail_loop(), name="mail-sync")
    except Exception as e:
        _mail_task = None
        logger.warning("mail scheduler skipped: %s", e)

    # 数据源健康：每天比一次 Sorftime 的接口清单（不花点）；实测每周一次（花点，默认关）。
    try:
        from app.services.source_canary import scheduler_loop as _health_loop
        _health_task = None if skip_bg else asyncio.create_task(_health_loop(), name="source-health")
    except Exception as e:
        _health_task = None
        logger.warning("source health scheduler skipped: %s", e)

    # AI 命令行额度：随机 20–40 分钟读一次（服务器监控 → AI 额度），可在面板上关掉。
    try:
        from app.services.quota.service import scheduler_loop as _quota_loop
        _quota_task = None if skip_bg else asyncio.create_task(_quota_loop(), name="quota-monitor")
    except Exception as e:
        _quota_task = None
        logger.warning("quota scheduler skipped: %s", e)

    # AI 命令行多账号：库里有账号才读各账号额度；开了自动切换时 5 分钟一次（ADR-0073）。
    try:
        from app.services.cli_accounts.service import scheduler_loop as _accounts_loop
        _accounts_task = None if skip_bg else asyncio.create_task(_accounts_loop(), name="cli-accounts")
    except Exception as e:
        _accounts_task = None
        logger.warning("cli accounts scheduler skipped: %s", e)

    # 撞上限后接着做（ADR-0074）：恢复策略登记给智能体层；任务台到点续跑 + 终端会话钩子各一个轮询。
    try:
        from app.services.cli_accounts import resume as _limit_resume
        from app.services.console_bridge.turns import resume_loop as _console_resume_loop
        _limit_resume.install()
        _resume_task = None if skip_bg else asyncio.create_task(_console_resume_loop(), name="console-resume")
        _hooks_task = None if skip_bg else asyncio.create_task(_limit_resume.hooks_loop(), name="limit-hooks")
    except Exception as e:
        _resume_task = _hooks_task = None
        logger.warning("limit resume skipped: %s", e)

    from app.services.commerce import follow as _commerce, ad_sync as _ad_sync
    from app.services.digital import launch as _launch
    from app.services.data_gateway import refresh as _web_refresh
    _web_refresh_task = None if skip_bg else asyncio.create_task(_web_refresh.loop(), name="warehouse-web-refresh")
    _digital_task = None if skip_bg else asyncio.create_task(_launch.loop(), name="digital-employees")
    _ad_task = None if skip_bg else asyncio.create_task(_ad_sync.loop(), name='ad-reconciliation')
    _commerce_task = None if skip_bg else asyncio.create_task(_commerce.loop(), name="commerce-readback")

    # 领星 weekly advisory automation scheduler (gated by lingxing_auto_enabled).
    try:
        from app.services.lingxing_automation import scheduler_loop as _lx_auto_loop
        _lingxing_auto_task = None if skip_bg else asyncio.create_task(_lx_auto_loop(), name="lingxing-auto")
    except Exception as e:
        _lingxing_auto_task = None
        logger.warning("lingxing auto scheduler skipped: %s", e)

    # IvyeaAgent daemon 是 IvyeaOps 的子进程，没有独立的 systemd 单元 —— 也就是说
    # **每次 `systemctl restart ivyea-ops` 都会把它一起带走**，之后只有当某个请求
    # 恰好调到 ensure_available() 才会被重新拉起。结果就是重启后一段时间里
    # 会话列表是空的、删除会话失败、定时任务到点跑不起来。
    # 这里在启动时主动拉一次（后台线程，不拖慢 boot），把这一类"重启后短暂不可用"
    # 一次性解决掉。
    async def _warm_agent() -> None:
        try:
            from app.services.ivyea_agent_service import ensure_available
            status = await asyncio.to_thread(ensure_available)
            logger.info("ivyea-agent available: %s", status.get('available'))
        except Exception as e:  # noqa: BLE001 — 拉不起来不该挡住 ops 启动
            logger.warning("ivyea-agent warmup skipped: %s", e)

    _warm_task = None if skip_bg else asyncio.create_task(_warm_agent(), name="agent-warmup")

    # 定时任务调度器：每 30s 看一眼有没有到点的任务。
    try:
        from app.services.schedules import scheduler_loop as _sched_loop
        _scheduler_task = None if skip_bg else asyncio.create_task(_sched_loop(), name="agent-scheduler")
    except Exception as e:
        _scheduler_task = None
        logger.warning("agent scheduler skipped: %s", e)

    try:
        yield
    finally:
        # skip_bg 时这些任务压根没起，值是 None —— 统一按"有才取消/等待"处理，
        # 免得关停路径上冒 AttributeError（那会让每个测试的 teardown 都吐一堆噪音）。
        for _task in (*_bot_watchers, _web_refresh_task, _digital_task, _ad_task, _commerce_task, _warm_task, _scheduler_task, _watchdog_task, _market_task, _cockpit_task,
                      _archive_task, _lingxing_auto_task, _bi_task, _mail_task, _automation_task, _health_task, _quota_task, _accounts_task, _resume_task, _hooks_task):
            if _task is not None:
                _task.cancel()
        for _task in (*_bot_watchers, _web_refresh_task, _watchdog_task, _market_task, _archive_task):
            if _task is None:
                continue
            try:
                await _task
            except (asyncio.CancelledError, Exception):
                logger.debug("_task 失败（旁路，已忽略）", exc_info=True)
        try:
            from app.services import terminal_service
            await terminal_service.shutdown_live_sessions()
        except Exception as e:
            logger.warning("live terminal shutdown error: %s", e)
        try:
            from app.services.pty_manager import manager as _pty_mgr
            await _pty_mgr.shutdown()
        except Exception as e:
            logger.warning("pty manager shutdown error: %s", e)
        logger.info("stopped")


# 组装根：把共享层（共享层接入点 / 外部智能体说明 / 知识库检索）装进 agent_backends 的端口。
# 适配器只认端口、不 import 共享层 —— 依赖方向见 agent_backends/ops_port.py。
from app.services.shared_layer import port as _shared_layer_port  # noqa: E402

_shared_layer_port.install()

app = FastAPI(
    title="IvyeaOps",
    description="Personal Amazon operations hub",
    version="0.1.0",
    lifespan=lifespan,
)

# CORS: only needed in dev mode when Vite dev server (5174) calls us at 8001.
# In production the SPA is served by FastAPI itself, same origin.
if settings.dev_mode:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5174", "http://127.0.0.1:5174"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


# --- CSRF: Origin allow-list for state-changing /api/* requests ---
# Cookie-based sessions are vulnerable to CSRF, so we require that unsafe
# requests carry an Origin header pointing at one of our trusted hosts. In
# dev_mode we extend the list with the Vite dev server origins automatically.
_ALLOWED = set(settings.allowed_origins)
if settings.dev_mode:
    _ALLOWED.update({"http://localhost:5174", "http://127.0.0.1:5174"})


@app.middleware("http")
async def _user_context(request: Request, call_next):
    """Set the current-user contextvar in the request's async context so it
    reliably reaches async streaming endpoints (e.g. AI synthesis must be
    HTTP-only for non-admin users). Best-effort: never raises — real auth
    enforcement stays in the require_user/require_admin dependencies."""
    token = request.cookies.get(settings.session_cookie_name)
    context = ""
    if token:
        try:
            from app.core.security import _resolve_session_principal, current_session, current_user, session_digest
            user = _resolve_session_principal(token)
            current_user.set(user)
            current_session.set(session_digest(token))
            # 不把 Cookie 或身份字段交给脚本。该标记只负责发现换号，绝不授予任何权限。
            scope = (token, user["role"], sorted(user.get("permissions") or []))
            context = hashlib.sha256(repr(scope).encode()).hexdigest()
        except Exception:
            logger.debug("current_user.set 失败（旁路，已忽略）", exc_info=True)
    expected = request.headers.get("X-Ops-Context")
    # 同源浏览器窗口共享 Cookie。未升级的旧页面不会发送绑定标记，不能让
    # 它在换号后用新身份读写报告。非浏览器脚本保留独立 Cookie 会话兼容。
    # 这只是客户端兼容保护，身份与权限仍由服务端的会话依赖核实。
    report = request.url.path.startswith(("/api/shopping/", "/api/market/", "/api/playbook/", "/api/insight/jobs", "/api/deep-analysis/"))
    agent = request.headers.get("user-agent", "")
    browser = "sec-fetch-mode" in request.headers or "Mozilla/" in agent or "IvyeaOpsAndroid" in agent
    if (expected and expected != context) or (report and token and (not context or (browser and not expected))):
        return JSONResponse(status_code=409, content={"detail": "登录状态已变化，请刷新页面"},
                            headers={"X-Ops-Context-Changed": "1", "Cache-Control": "no-store"})
    from app.services.data_gateway import local_history
    with local_history.page_scope(request, bool(context and expected == context)) as view:
        response = await call_next(request)
        if view and view.version:
            if not await asyncio.to_thread(local_history.still_current):
                return JSONResponse(status_code=409, content={"detail": "本机历史归属已变化，请刷新页面"},
                                    headers={"Cache-Control": "private, no-store"})
            response.headers["Cache-Control"] = "private, no-store"
    if report:
        response.headers["Cache-Control"] = "private, no-store"
    if request.url.path == "/api/auth/me" and context and response.status_code == 200:
        response.headers["X-Ops-Context"] = context
        response.headers["Cache-Control"] = "no-store"
    return response


@app.middleware("http")
async def _origin_guard(request: Request, call_next):
    # Only guard API writes; GETs and non-API routes (SPA) are unaffected.
    if request.method in _UNSAFE_METHODS and request.url.path.startswith("/api/"):
        # The IvyeaAgent↔Ops bridge is a server-to-server callback authenticated
        # by an explicit bridge token (not a cookie session), so it carries no
        # Origin/Referer and is NOT CSRF-vulnerable. Without this exemption the
        # whole agent→board flow (market_generate_report etc.) gets 403'd.
        if request.url.path.startswith("/api/ivyea-agent-bridge/"):
            return await call_next(request)

        # 对外 MCP 同理：连过来的是 Claude Desktop / Cursor，不是浏览器，
        # 不带 Origin/Referer。它认的是 Authorization 头里的 Bearer 令牌而不是
        # Cookie 会话 —— 浏览器没法在跨站请求上凭空加一个 Bearer 头，
        # 所以这条路径本来就不在 CSRF 的攻击面里。不豁免的话整个功能直接 403。
        if request.url.path == "/api/mcp" or request.url.path.startswith("/api/mcp/"):
            return await call_next(request)

        # 桌面本机节点：认 Authorization 头里的 ivnode_ 令牌，不认 Cookie（ADR-0089）。
        if request.url.path.startswith("/api/desk-node/"):
            return await call_next(request)

        # Bot 的 Webhook / 飞书入口：URL 里的令牌就是凭据，不认 Cookie（ADR-0081）。
        if request.url.path.startswith("/api/bot-hooks/"):
            return await call_next(request)

        # Native app requests (no browser CSRF risk) — skip origin check.
        ua = request.headers.get("user-agent", "")
        if "IvyeaOpsAndroid" in ua:
            return await call_next(request)

        origin = request.headers.get("origin")
        # Fall back to Referer when Origin is absent (some older browsers or
        # form submissions strip Origin on same-origin POSTs).
        if not origin:
            referer = request.headers.get("referer", "")
            if referer:
                # Strip path: keep scheme://host[:port].
                from urllib.parse import urlsplit

                parts = urlsplit(referer)
                if parts.scheme and parts.netloc:
                    origin = f"{parts.scheme}://{parts.netloc}"
        if _ALLOWED and origin not in _ALLOWED:
            return JSONResponse(
                status_code=403,
                content={"detail": "origin not allowed"},
            )
    return await call_next(request)


# --- 可观测性：request_id 贯穿 + 统一错误契约 ---
# 注册顺序即洋葱顺序：**最后注册的最先执行**。request_id 必须是最外层，
# 这样它下面每一层（用户上下文、CSRF、路由、异常处理）打的日志都带得上 id。
@app.middleware("http")
async def _request_id(request: Request, call_next):
    # 反代/网关可能已经分配过 id，有就沿用，方便和 nginx 日志对上。
    rid = (request.headers.get("x-request-id") or "").strip()[:64] or obs.new_request_id()
    request.state.request_id = rid
    token = obs.REQUEST_ID.set(rid)
    started = time.monotonic()
    try:
        response = await call_next(request)
        response.headers["X-Request-Id"] = rid
        _log_access(request, response.status_code, time.monotonic() - started)
        return response
    finally:
        obs.REQUEST_ID.reset(token)


def _log_access(request: Request, status: int, elapsed: float) -> None:
    """自己记一条访问日志。

    **为什么不靠 uvicorn 自带的那条**：uvicorn 在协议层记录访问日志，那已经在
    ASGI 应用之外 —— 我们的 contextvar 早被 reset 了，所以它那行永远是 [-]，
    带不上 request_id。而"让用户贴一个 id 就能查到整条链路"这件事，恰恰要求
    每个请求至少有一行带 id 的日志。

    分级是为了别把日志刷爆：前端有大量轮询，全 INFO 会让真正有用的那几行淹掉。
    出错的、慢的走 INFO（这两类正是用户会来报的），其余降到 DEBUG。
    """
    level = logging.INFO if (status >= 400 or elapsed >= 1.0) else logging.DEBUG
    logger.log(level, "%s %s -> %s (%.0fms)",
               request.method, request.url.path, status, elapsed * 1000)


# status → 稳定错误码 + 给用户的下一步动作。code 是给前端做分支的，
# 不随文案改动；hint 是说人话的"我该怎么办"。
_ERROR_CODES: dict[int, tuple[str, str]] = {
    400: ("BAD_REQUEST", ""),
    401: ("UNAUTHORIZED", "会话已过期，请重新登录。"),
    403: ("FORBIDDEN", "当前账号没有该模块的权限，请让管理员在「用户管理」里开通。"),
    404: ("NOT_FOUND", ""),
    409: ("CONFLICT", ""),
    422: ("INVALID_PARAMS", ""),
    429: ("RATE_LIMITED", "请求过于频繁，请稍候再试。"),
    500: ("INTERNAL_ERROR", "完整堆栈已记录在本机日志里；可在「系统配置」导出诊断包附到 issue。"),
    502: ("UPSTREAM_ERROR", "上游服务（模型或数据源）没有正常返回，稍后重试或换一个 provider。"),
    503: ("UNAVAILABLE", "依赖的服务暂时不可用。"),
    504: ("UPSTREAM_TIMEOUT", "上游服务超时，稍后重试。"),
}


def _error_body(request: Request, status_code: int, message: str) -> dict:
    """错误响应体。

    **detail 必须保留**：前端 client.ts 读的就是 `err.response.data.detail`
    （见 client/src/api/client.ts 的错误归一化），改成只给 error 会让全站错误
    提示同时变哑。所以这里是**增量**的 —— 老字段原样留着，新增 error 对象。
    """
    code, hint = _ERROR_CODES.get(status_code, ("ERROR", ""))
    # 对外 MCP 认的是 Bearer 令牌，不是浏览器会话。给对面的 Agent 一句
    # "请重新登录"，它既没有登录这个动作可做，也会把这句话原样转述给用户。
    path = request.url.path
    if status_code in (401, 403) and (path == "/api/mcp" or path.startswith("/api/mcp/")):
        hint = "MCP 令牌无效、已过期、已撤销，或缺少该工具需要的权限。请在 IvyeaOps「系统配置 → 对外 MCP」重新生成。"
    info = {
        "code": code,
        "message": message,
        "request_id": getattr(request.state, "request_id", ""),
        "hint": hint,
    }
    # /api/agents/* 是从 claudecodeui 移植来的前端在用，它的契约是 `data.error` 为
    # **字符串**（几十处 setError(data.error) 直接渲染）。给它对象会让 React 抛
    # "Objects are not valid as a React child" 整页崩，或显示成 [object Object]。
    # 这一段让 error 回到字符串，结构化信息挪到 error_info，不丢。
    if path.startswith("/api/agents/"):
        return {"detail": message, "error": message, "error_info": info}
    return {"detail": message, "error": info}


@app.exception_handler(StarletteHTTPException)
async def _http_exception_handler(request: Request, exc: StarletteHTTPException):
    message = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
    headers = dict(getattr(exc, "headers", None) or {})
    rid = getattr(request.state, "request_id", "")
    if rid:
        headers["X-Request-Id"] = rid
    return JSONResponse(
        status_code=exc.status_code,
        content=_error_body(request, exc.status_code, message),
        headers=headers,
    )


@app.exception_handler(ServiceError)
async def _service_error_handler(request: Request, exc: ServiceError):
    """服务层的业务异常：响应与 HTTPException 完全一致（见 app/core/errors.py）。"""
    return await _http_exception_handler(
        request, StarletteHTTPException(status_code=exc.status_code, detail=exc.detail))


@app.exception_handler(ContractError)
async def _contract_error_handler(request: Request, exc: ContractError):
    """移植接口的固定错误格式：响应体原样给出（见 app/core/errors.py）。"""
    return JSONResponse(status_code=exc.status_code, content=exc.body)


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception):
    """未捕获异常：**先把完整堆栈落盘**，再给用户一个能追溯的 id。

    在此之前这类错误只会出现在 stdout（自托管用户多数看不到），用户能反馈的
    只有"报错了"。现在他贴一个 request_id，你就能在 data/logs 里 grep 到全链路。
    """
    rid = getattr(request.state, "request_id", "")
    logger.exception(
        "未捕获异常 %s %s (request_id=%s)", request.method, request.url.path, rid or "-"
    )
    headers = {"X-Request-Id": rid} if rid else None
    return JSONResponse(
        status_code=500,
        content=_error_body(request, 500, "服务器内部错误，请把 request_id 反馈给我们。"),
        headers=headers,
    )


# --- API routes (prefixed /api) ---
# IMPORTANT: must be registered BEFORE the SPA catch-all below.
# Admin-only dependency: locks routers that can execute code / touch the
# filesystem / change config. Registered (non-admin) users get 403.
_ADMIN = [Depends(require_admin)]

app.include_router(health.router, prefix="/api", tags=["health"])
app.include_router(auth.router, prefix="/api/auth", tags=["auth"])
app.include_router(companion.router, prefix="/api/companion", tags=["companion"])
# --- Admin-only (code-exec / filesystem / config / server) ---
# Grantable modules: admin OR a user granted the matching module key. The four
# "分析工具" backends share the "tools" key.
app.include_router(amazon.router, prefix="/api/amazon", tags=["amazon"], dependencies=[Depends(require_module("tools"))])
app.include_router(ad_audit.router, prefix="/api/ad-audit", tags=["ad-audit"], dependencies=[Depends(require_module("tools"))])
app.include_router(monitor.router, prefix="/api/monitor", tags=["monitor"], dependencies=[Depends(require_module("servmon"))])
app.include_router(skill.router, prefix="/api/skill", tags=["skill"], dependencies=[Depends(require_module("skill-hub"))])
# 能力市场：与 Skill 中心同属一个板块权限。默认关闭（会外联），见 services/skill_market。
app.include_router(skill_market_router.router, prefix="/api/skill-market", tags=["skill-market"], dependencies=[Depends(require_module("skill-hub"))])
# 对外 MCP：**故意不挂 require_user** —— 它认的是 Bearer 令牌（见 services/mcp_tokens），
# 因为连过来的是 Claude Desktop / Cursor，不是浏览器，没有会话 Cookie 可用。
# 令牌的签发与撤销走下面这组管理接口，只有管理员能动。
app.include_router(mcp_server_router.router, prefix="/api/mcp", tags=["mcp"])
app.include_router(mcp_tokens_router.router, prefix="/api/mcp-admin", tags=["mcp"])
# 通知渠道与 AI 预算：改的是"这台机器往哪儿发请求"，只有管理员能动。
app.include_router(notify_router.router, prefix="/api/notify", tags=["notify"])
app.include_router(brain.router, prefix="/api/brain", tags=["brain"], dependencies=[Depends(require_module("brain"))])
app.include_router(listing_router.publishing.media, prefix="/api", tags=["listing-media"])
app.include_router(listing_router.router, prefix="/api/listing", tags=["listing"], dependencies=[Depends(require_module("listing"))])
app.include_router(image_translate_router.router, prefix="/api/image-translate", tags=["image-translate"], dependencies=[Depends(require_module("image-translate"))])
app.include_router(terminal.router, prefix="/api/terminal", tags=["terminal"], dependencies=[Depends(require_module("terminal"))])
# /agents (old native Workspace agent hub) retired — superseded by the native
# Agents backend below. 老的 agent_hub / mcp 路由已随前端 AgentChat/workspace 一起
# 退役（对应前端文件本次已删）；/agents 路由由 agents UI 承担，
# agent 的 MCP 走 /api/ivyea-agent/mcp/servers。
# Agents native backend (replaces the external Node :3002 service). REST is
# gated by the same "agents" board permission; WS does its own cookie auth.
app.include_router(agents_api_router, prefix="/api/agents", tags=["agents"], dependencies=[Depends(require_module("agents"))])
app.include_router(agents_ws_router, prefix="/api/agents", tags=["agents-ws"])
app.include_router(ivyea_agent.router, prefix="/api/ivyea-agent", tags=["ivyea-agent"], dependencies=[Depends(require_module("agents"))])
app.include_router(ivyea_agent.bridge_router, prefix="/api/ivyea-agent-bridge", tags=["ivyea-agent-bridge"])
app.include_router(deep_analysis_router.router, prefix="/api/deep-analysis", tags=["deep-analysis"], dependencies=[Depends(require_module("tools"))])
app.include_router(selection_router.router, prefix="/api/selection", tags=["selection"], dependencies=[Depends(require_module("tools"))])
app.include_router(skill_tools_router.router, prefix="/api/skill-tools", tags=["skill-tools"], dependencies=[Depends(require_module("tools"))])
# 定时任务：与任务台同属 agents 模块授权（本质是"让 Agent 到点自己跑一轮"）。
app.include_router(schedules_router.router, prefix="/api", tags=["schedules"], dependencies=[Depends(require_module("agents"))])
# --- Admin-only: config / other users / infra (never grantable) ---
app.include_router(hub_settings_router.router, prefix="/api", tags=["settings"], dependencies=_ADMIN)
app.include_router(global_agent_router.router, prefix="/api", tags=["settings"], dependencies=_ADMIN)
app.include_router(data_sources_router.router, prefix="/api", tags=["data-sources"], dependencies=_ADMIN)
app.include_router(desk_router.router, prefix="/api", tags=["desk"], dependencies=_ADMIN)
# 节点端：Bearer ivnode_ 令牌（不认 Cookie），不加管理员依赖；Origin 守卫对 /api/desk-node/ 豁免
app.include_router(desk_router.node_router, prefix="/api/desk-node", tags=["desk"])
app.include_router(projects_router.router, prefix="/api", tags=["projects"], dependencies=_ADMIN)
app.include_router(git_router.router, prefix="/api", tags=["git"], dependencies=_ADMIN)
app.include_router(setup_router.router, prefix="/api", tags=["setup"], dependencies=_ADMIN)
app.include_router(autofix_router.router, prefix="/api", tags=["autofix"], dependencies=_ADMIN)
app.include_router(lingxing_router.router, prefix="/api/lingxing", tags=["lingxing"], dependencies=_ADMIN)
# 驾驶舱的促销/广告面：数据同源于领星，写通道也同一条 —— 权限就跟着领星走。
app.include_router(cockpit_router.router, prefix="/api/cockpit", tags=["cockpit"], dependencies=_ADMIN)
app.include_router(store_insights_router.router, prefix="/api/store", tags=["store"])
app.include_router(asin_router.router, prefix="/api/asin", tags=["asin"])
app.include_router(inbox_router.router, prefix="/api/inbox", tags=["inbox"])
# 产物预览的小工具（对话里的表格存成 xlsx）：只做格式转换，登录即可用。
app.include_router(preview_router.router, prefix="/api/preview", tags=["preview"])
app.include_router(media_router.router, prefix="/api/media", tags=["media"])
# 连接中心：读状态所有登录用户可用（自动化页页头），探测在路由里单独要求管理员。
app.include_router(connections_router.router, prefix="/api", tags=["connections"])
app.include_router(mail_router.router, prefix="/api/mail", tags=["mail"], dependencies=[Depends(require_module("mail"))])
# 自动化页：和原来的定时任务页同一道门（「智能体会话」板块），改动在路由里另要管理员。
app.include_router(automation_router.router, prefix="/api/automation", tags=["automation"],
                   dependencies=[Depends(require_module("agents"))])
# Bot 中控台：同一道门（「智能体会话」板块）。见 ADR-0080。
app.include_router(digital_router.router, prefix="/api/digital", tags=["bots"], dependencies=_ADMIN)
app.include_router(bots_router.router, prefix="/api/bots", tags=["bots"], dependencies=[Depends(require_module("agents"))])
# 不挂登录：令牌即凭据（ADR-0081）
app.include_router(bot_hooks_router.router, prefix="/api/bot-hooks", tags=["bots"])
app.include_router(bi_router.router, prefix="/api/bi", tags=["bi"])
# --- Open to all registered users (analytical; AI forced HTTP-only) ---
app.include_router(shopping_router.router, prefix="/api/shopping", tags=["shopping"], dependencies=_ADMIN)
app.include_router(market_router.router, prefix="/api/market", tags=["market"])
app.include_router(playbook_router.router, prefix="/api/playbook", tags=["playbook"])
# 统一报告任务：市场调研 / 打法推荐对所有注册用户开放；深度分析类型在路由里按 kind 再查「分析工具」权限
app.include_router(insight_router.router, prefix="/api/insight", tags=["insight"])
app.include_router(home_router.router, prefix="/api/home", tags=["home"])
app.include_router(assistant_router.router, prefix="/api/assistant", tags=["assistant"])
app.include_router(help_router.router, prefix="/api", tags=["help"])

# 任务台能力：从上面这些接口自动生成（见 services/capabilities）。只登记 app，
# 真正生成推迟到第一次用，不拖慢启动。
from app.services.capabilities import registry as _capabilities  # noqa: E402

app.state.allowed_origins = _ALLOWED
_capabilities.set_app(app)


# --- Frontend: serve React SPA (client/dist) ---
# Strategy:
#   /assets/*           -> static files (JS/CSS chunks hashed by Vite)
#   /favicon.ico        -> static file if exists
#   everything else     -> index.html (SPA fallback for React Router)
_CLIENT_DIST = settings.root_dir / "client" / "dist"

# `.woff2` is missing from the stdlib mimetypes table on some distros (this
# server included), so FileResponse guessed `text/plain` for the self-hosted
# fonts. Browsers still load a font with the wrong MIME, but any proxy or
# security header that keys off content-type would be looking at a lie —
# register it once here instead of hard-coding a media_type at each call site.
mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("font/woff", ".woff")


class _HashedAssets(StaticFiles):
    """/assets/* 的文件名带内容哈希（Vite 产物），内容变了名字就变，可以永久缓存。

    以前这里不带 Cache-Control，浏览器每次打开页面都要把首屏十几个文件逐个拿去服务端
    问一遍「变了没」（ETag → 304）。本机无所谓，部署在海外、从国内访问时每问一次就是
    一个跨境往返，登录页明显发慢。
    只给 200/304 加（304 带上它，老访客缓存里的条目也就顺势升级成长缓存）；
    404 不能被缓存，否则构建中途被请求过一次的文件会一直坏下去。
    """

    async def get_response(self, path, scope):  # type: ignore[override]
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


if _CLIENT_DIST.exists():
    _ASSETS = _CLIENT_DIST / "assets"
    if _ASSETS.exists():
        app.mount("/assets", _HashedAssets(directory=_ASSETS), name="assets")

    @app.get("/favicon.ico", include_in_schema=False)
    async def _favicon() -> FileResponse:
        fp = _CLIENT_DIST / "favicon.ico"
        if fp.is_file():
            return FileResponse(fp)
        raise HTTPException(status_code=404)

    @app.get("/{full_path:path}", include_in_schema=False)
    async def _spa_fallback(full_path: str) -> FileResponse:
        # Don't fall back for /api/* — those should 404 cleanly.
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException(status_code=404)
        # Serve any real file in dist root (e.g. robots.txt), otherwise
        # fall back to index.html so React Router handles the URL.
        candidate = _CLIENT_DIST / full_path
        if candidate.is_file():
            # Fonts are big (the bundled CJK face is 2MB) and their filenames
            # carry the version, so they can be cached hard. Everything else in
            # dist root keeps the default (ETag/Last-Modified revalidation).
            if full_path.startswith("fonts/"):
                return FileResponse(candidate, headers={
                    "Cache-Control": "public, max-age=31536000, immutable",
                })
            return FileResponse(candidate)
        index = _CLIENT_DIST / "index.html"
        if not index.is_file():
            raise HTTPException(status_code=404, detail="frontend not built")
        # index.html must always be fresh (it references hashed asset URLs).
        # no-store is the strongest guarantee — stubborn mobile browsers / proxies
        # honor it where they ignore no-cache, so updates appear without a manual
        # cache clear. The hashed /assets/* can still be cached forever.
        return FileResponse(index, headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache", "Expires": "0",
        })


if __name__ == "__main__":
    # Lets the launcher run a short `python -m app.main` instead of the long
    # uvicorn invocation; host/port come from .env via settings (single source).
    import uvicorn

    config = uvicorn.Config(app, host=settings.host, port=settings.port)
    with config.bind_socket() as listener:
        server = uvicorn.Server(config)
        server.run(sockets=[listener])
        if not server.started:
            raise SystemExit(3)
