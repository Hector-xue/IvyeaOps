"""全局 Agent 的统一协议：调用方只认这里的类型，不认识任何一家的命令行或 HTTP。

为什么要这一层（2026-12-09，ADR-0063）
------------------------------------
以前 ops 里「用到 AI」的地方有四条互不相干的路：板块文本走 agent serve 的 HTTP、审计起
``ivyea chat -p``、知识问答/会话压缩/自动修复各自起 ivyea 子进程、任务台直连 serve 的事件流。
每条都写死了 IvyeaAgent。用户要能换成 Claude Code / Codex / Antigravity / Hermes，
只改其中一条就会出现「设置里换了、某个板块还在用老的」。

所以把「一个 Agent 能干什么」抽成一个协议，四条路都只调协议；换 Agent = 换实现。

四种活
------
- ``generate``  纯文本生成：给材料、要成品（报告/JSON/标题）。不带工具。
- ``see``       看图：图片 + 问题 → 文字。不支持看图的后端 ``capabilities().vision`` 为 False，
                由 vision_router 改走「看图模型」槽，调用方不用管。
- ``run_task``  带工具的完整任务：自己调 MCP 取数、写报告；或在指定目录里改代码。
- ``detect``    装没装、什么版本、登录没有、能不能干活、差什么。

失败一律抛 :class:`AgentError`，``message`` 是给用户看的一句人话（哪一家、坏在哪、去哪修）。
**不悄悄换一家顶上** —— 去降级链时定下的原则（见 ai_synthesis_service 模块头）：
坏了就直说坏了，用户才知道该修哪儿。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, AsyncIterator, Optional, Protocol, runtime_checkable


class AgentError(RuntimeError):
    """某一家 Agent 没把活干成。``str(exc)`` 就是给用户看的那句话。"""

    def __init__(self, agent: str, message: str, *, kind: str = "failed") -> None:
        super().__init__(message)
        self.agent = agent
        #: unavailable（没装/没登录/服务没起） | failed（跑了但出错） | timeout | cancelled
        self.kind = kind


@dataclass(frozen=True)
class Capabilities:
    """一家 Agent 在 ops 里能接哪些活。界面按它决定显示哪些按钮。"""

    text: bool = True
    vision: bool = False
    #: run_task 能不能自己调工具（MCP）取数
    tools: bool = False
    #: 任务台：能续聊（有会话 id、能 resume）
    sessions: bool = False
    #: 任务台：工具调用前能停下来等人批准（逐个审批）
    permissions: bool = False
    #: 任务台：能反问用户（提问卡）
    questions: bool = False
    #: 任务台：能按轮回退
    rewind: bool = False
    #: 任务台：一轮进行中能插话
    inject: bool = False
    #: 原生读 SKILL.md 技能目录（不靠 MCP 也能用技能）
    native_skills: bool = False

    def to_dict(self) -> dict[str, bool]:
        return asdict(self)


@dataclass
class TextRequest:
    prompt: str
    system: str = ""
    #: 要不要把知识库检索结果带进去。机器要解析的输出（JSON/短标题）关掉：
    #: 检索注入会让模型在正文后面缀 [K1] 一类引用，一条 14 字的标题能被顶掉三分之一。
    retrieval: bool = True
    timeout: float = 300.0


@dataclass
class VisionRequest:
    prompt: str
    #: data URI（data:image/png;base64,...）。别的格式在入口就丢掉，不传给模型。
    images: list[str] = field(default_factory=list)
    timeout: float = 180.0


@dataclass
class TaskRequest:
    prompt: str
    system: str = ""
    max_steps: int = 40
    #: 在哪个目录里干活。None = 一个临时空目录（取数写报告用不着项目目录）。
    cwd: Optional[str] = None
    #: 允许改文件（自动修复这种）。False 时各家都只开只读 / 只开 ops 的 MCP 工具。
    write: bool = False
    timeout: float = 1800.0


@dataclass
class TaskResult:
    text: str
    session_id: str = ""
    cost_usd: Optional[float] = None
    #: 过程事件（工具调用 / 结果 / 中间文字），压缩过的，给审计页回放用
    events: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Detection:
    """一家 Agent 在本机的真实状态。全部来自探测，不来自配置里写了什么。"""

    id: str
    label: str
    installed: bool = False
    path: str = ""
    version: str = ""
    #: None = 判断不了（比如没有可读的凭据文件，但 CLI 可能另有登录方式）
    logged_in: Optional[bool] = None
    account: str = ""
    model: str = ""
    #: 能不能马上干活（装了 + 没确定没登录 + 服务在）
    ready: bool = False
    #: ready=False 时的原因，一句人话
    problem: str = ""
    #: 下一步怎么修（命令或去哪个页面）
    fix: str = ""
    capabilities: Capabilities = field(default_factory=Capabilities)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["capabilities"] = self.capabilities.to_dict()
        return d


@runtime_checkable
class AgentBackend(Protocol):
    """一家 Agent 的适配器。实现放在 agent_backends/<id>.py，由 registry 注册。"""

    id: str
    label: str

    def capabilities(self) -> Capabilities: ...

    def detect(self) -> Detection: ...

    def generate(self, req: TextRequest) -> AsyncIterator[str]: ...

    def see(self, req: VisionRequest, observed: Optional[dict] = None) -> AsyncIterator[str]: ...

    async def run_task(self, req: TaskRequest) -> TaskResult: ...
