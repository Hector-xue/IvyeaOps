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

调用方**只认能力，不认名字**（2026-12-09 解耦复查）：要分情况时问 :class:`Capabilities`
里的标记位，或用 ``isinstance(backend, SharedConfigurable / KnowledgeHome)`` 看它实现了
哪组可选方法。``registry.current_id() == "某家"`` 这种写法由 tests/test_architecture.py 拦下。

ops 给智能体的东西（共享层地址和令牌、外部智能体用法说明、知识库检索）走 :mod:`.ops_port`
注入，适配器不 import 共享层 —— 依赖只朝一个方向。

失败一律抛 :class:`AgentError`，``message`` 是给用户看的一句人话（哪一家、坏在哪、去哪修）。
**不悄悄换一家顶上** —— 去降级链时定下的原则（见 ai_synthesis_service 模块头）：
坏了就直说坏了，用户才知道该修哪儿。
"""
from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Optional, Protocol, runtime_checkable


class AgentError(RuntimeError):
    """某一家 Agent 没把活干成。``str(exc)`` 就是给用户看的那句话。"""

    def __init__(self, agent: str, message: str, *, kind: str = "failed",
                 resets_at: Optional[float] = None) -> None:
        super().__init__(message)
        self.agent = agent
        #: unavailable（没装/没登录/服务没起） | failed（跑了但出错） | timeout | cancelled
        #: | limit（订阅额度用完了，见 limits.py：切账号或等重置后能接着做）
        self.kind = kind
        #: kind=limit 时：额度几点重置（秒级时间戳；那一家没说就是 None）
        self.resets_at = resets_at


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
    #: ops 共享层（知识库 / 记忆 / 技能 / 数据源）是它自己的一部分，不用「接入」
    builtin_shared: bool = False
    #: 能在 系统配置 → 智能体 里单独指定模型（False = 模型在别处管，比如 IvyeaAgent 的模型在「IvyeaAgent 设置」里管）
    model_override: bool = True
    #: 任务台直接说它自己的协议（ops 不用经 console_bridge 转一道）
    native_console: bool = False
    #: 它就是知识库的家：知识库对话直接交给它答，ops 不用先检索再拼提示词
    native_knowledge: bool = False
    #: 自带多档看图链（主脑直读 / 旁路 / 本地 OCR），全局智能体不能看图时可以由它代看
    vision_chain: bool = False
    image_generation: bool = False
    #: 支持只读任务临时挂载本轮 MCP，不依赖长期登记或用户预配置的工具。
    scoped_mcp: bool = False
    #: 独立工作树沙箱写入。禁用命令联网、共享工具和额外授权，要求完整的命令回执。
    workspace_write: bool = False
    #: generate 禁用执行工具，允许受控讨论和文字复核。
    isolated_text: bool = False
    #: 仅接受用户提供的公开关键词，独立请求，验证检索事件。
    public_research: bool = False
    #: 仅按当前授权临时挂载共享层，不向用户配置写入永久凭据。
    transient_shared: bool = False
    #: 关闭工具仍可使用原生会话，适配器强制工具白名单为空。
    native_text_chat: bool = False

    def to_dict(self) -> dict[str, bool]:
        return asdict(self)


@runtime_checkable
class PublicResearch(Protocol):
    async def search_public(self, query: str, *, model: str, reasoning_effort: str) -> str: ...


@runtime_checkable
class ImageGenerator(Protocol):
    """有独立内置生图工具的适配器。只返回真实图片，不接受模型自报的路径。"""
    def image_problem(self) -> str: ...

    async def generate_image(self, prompt: str, size: str, images: list[bytes]) -> bytes: ...


@dataclass
class TextRequest:
    prompt: str
    system: str = ""
    #: 要不要把知识库检索结果带进去。机器要解析的输出（JSON/短标题）关掉：
    #: 检索注入会让模型在正文后面缀 [K1] 一类引用，一条 14 字的标题能被顶掉三分之一。
    retrieval: bool = True
    timeout: float = 300.0
    model: str = ""
    reasoning_effort: str = ""
    #: 显式一次性请求不要由外部 CLI 在本机另建会话。
    persist: bool = True
    #: 只接受纯文字的完整终帧，不能使用工具。
    isolated: bool = False


@dataclass
class VisionRequest:
    prompt: str
    #: data URI（data:image/png;base64,...）。别的格式在入口就丢掉，不传给模型。
    images: list[str] = field(default_factory=list)
    timeout: float = 180.0


#: 进度回调：``(kind, text)``。kind = ``text``（正文增量，给实时预览）| ``step``（一句人话进度，
#: 比如「正在调用 sorftime.product…」）。回调里抛的异常一律吞掉 —— 看进度的人不能把活弄坏。
ProgressFn = Callable[[str, str], None]


def report_progress(fn: Optional[ProgressFn], kind: str, text: str) -> None:
    """适配器统一用这个发进度：没有回调、文字为空、回调自己出错，都不影响任务本身。"""
    if fn is None or not text:
        return
    try:
        fn(kind, text)
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger("ivyea.services.agent_backends.protocol").debug("进度回调出错（已忽略）", exc_info=True)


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
    #: 这次活对应的技能，Skill 中心里的名字（如 ``amazon/amazon-asin-cosmo-rufus-audit``）。外部
    #: 智能体在说明里被点名、经共享层的技能工具去读（Skill 中心里没有这个技能就不点名）。
    skill: str = ""
    #: 同一个技能在「随 ops 打包那一家」自带技能库里的 id（如 ``amazon.asin_cosmo_rufus_audit``）。
    #: 那一家直接加载它；别家不认识这个 id，忽略。
    builtin_skill: str = ""
    #: 开跑前让后端自己检索一遍知识库（IvyeaAgent 的 inject_retrieval）。别家经共享层自己查。
    retrieval: bool = False
    #: 进度回调（见 :data:`ProgressFn`）。取消：调用方 cancel 掉 run_task 所在的 asyncio 任务，
    #: 适配器负责让那一家**真的停下**（杀进程树 / 调它的停止接口），不能只是不读了。
    on_progress: Optional[ProgressFn] = None
    # 原生支持时开启目标自检。执行权限仍只取决于 write 等授权。
    goal_mode: bool = False
    model: str = ""
    reasoning_effort: str = ""
    #: 显式一次性请求不要由外部 CLI 在本机另建会话。
    persist: bool = True


@dataclass
class ChatRequest:
    """任务台的一轮对话（流式、可续聊）。

    ``resume`` 是**那一家自己的**会话 id（上一轮 ``session`` 事件给的）；续聊必须在同一个
    ``cwd`` 里（Claude Code 按目录存会话）。不能原生续聊的后端由调用方把之前的轮次放进
    ``history``（[{role, content}]）。
    """
    message: str
    system: str = ""
    resume: str = ""
    cwd: str = ""
    #: 允许改文件、跑命令（任务台「完全放行」档）。False = 只开 ops 共享层的工具。
    write: bool = False
    history: list[dict[str, str]] = field(default_factory=list)
    timeout: float = 1800.0
    #: 逐步审批 / 提问卡的回调（任务台「审批放行」档、或开了提问卡时由调用方给）。
    #: 入参 {kind: permission|question, id, tool, input, title}；
    #: 回 {allow: bool, message: str} 或（提问）{answers: {问题原文: 选项}}。
    ask: Optional[Callable[[dict], Awaitable[dict]]] = None
    #: 审批放行档：write=True 时改文件、跑命令前每一步都经 ask 问人。False 的完全放行档直接做。
    approve_writes: bool = False
    #: 有人在看、画得出选项卡：允许模型拿不准时停下来问（需要 ask）。
    questions: bool = False
    #: 跑着时插话：调用方往里放 (text, ack)。后端写进这一轮后**当场**调 ack(True)，接不上调 ack(False)。
    #: ack 是同步的：调用方在里面把「收到追加指令」那一帧排进去，顺序才一定在模型对它的回应之前。
    inbox: Optional["asyncio.Queue[tuple[str, Callable[[bool], None]]]"] = None
    goal_mode: bool = False
    model: str = ""
    reasoning_effort: str = ""
    # 只传本轮用户明确选择的技能，由适配器经共享层核验并加载。
    skill: str = ""
    use_tools: bool = True
    persist: bool = True
    retrieval: bool = True
    local_summary_only: bool = False


#: chat() 吐出的事件，各家翻译成这几种（kind 字段）：
#:   session   {id}                     那一家的会话 id（下一轮 resume 用）
#:   text      {text}                   正文增量
#:   tool_start {id, name, input}       开始调一个工具
#:   tool_end  {id, ok, content}        工具结果
#:   done      {text, cost_usd, usage}  这一轮结束（text = 整段终稿）
ChatEvent = dict


@dataclass
class TaskResult:
    text: str
    session_id: str = ""
    cost_usd: Optional[float] = None
    #: 人民币计价的后端（IvyeaAgent）报的花费
    cost_cny: Optional[float] = None
    #: 过程事件（工具调用 / 结果 / 中间文字），压缩过的，给审计页回放用
    events: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class WorkspaceResult:
    """完整一轮写入的终稿和命令回执。非零退出码保留给审查者判断。"""
    text: str
    checks: list[dict[str, Any]]


@runtime_checkable
class WorkspaceWriter(Protocol):
    """单次派发，不换号重放。工具结果不明或没有终帧必须拒收。"""
    async def run_workspace(self, req: TaskRequest) -> WorkspaceResult: ...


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
    #: ready=False 的类别：``setup``（还没配，不算坏）| ``network``（服务没起来 / 连不上）|
    #: ``auth``（没登录 / 缺凭据）| ``other``。连接中心按它挑卡片的颜色和说法。
    problem_kind: str = ""
    #: 模型服务商的显示名（「DeepSeek」这种）。空 = 用 label。
    provider: str = ""
    #: 它最近一次真实调用模型的结果 ``{ok, error, kind}``；不知道 = None。只看凭据在不在的话，
    #: 「服务商和模型名对不上、每次都 400」的状态会一直显示成就绪。
    last_call: Optional[dict] = None
    #: 能用，但有一件事值得提醒（比如「没有免审批的数据源，审计会写成推断版」）。
    notice: str = ""
    #: 它在 ops 里有自己的一块设置（模型 / API Key / 服务地址这类只属于它的东西）时，那块设置的名字；
    #: 界面按名字从设置面板注册表里取（client/src/lib/agentSettingsPanels），没有就空。
    #: 「全局智能体」卡只管选谁、实测、共享层，这一家自己的设置在它自己的卡里。
    settings_panel: str = ""
    session_hint: str = ""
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

    # 可选：``chat(req: ChatRequest) -> AsyncIterator[ChatEvent]``。实现了的后端在任务台里
    # 流式出字、原生续聊；没实现的由 console_bridge 退回 run_task + 历史回放（一次出整段）。


@dataclass(frozen=True)
class SharedServer:
    """ops 共享层的一个接入点：给某一家智能体用的 MCP 地址 + 它自己的令牌。"""

    name: str
    url: str
    token: str
    tool_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class SkillMount:
    """要挂进原生技能目录的一个技能：目录名 + 源目录绝对路径。"""

    name: str
    source: str


@runtime_checkable
class SharedConfigurable(Protocol):
    """能把 ops 共享层**写进自己配置**的后端（用户自己开的会话也能用上同一份记忆和知识库）。

    每家用它自己的命令行写配置。``skills`` 只有 ``capabilities().native_skills`` 的后端会用到。
    """

    def shared_status(self, server: SharedServer) -> dict: ...

    def shared_connect(self, server: SharedServer, skills: list[SkillMount]) -> dict: ...

    def shared_disconnect(self, name: str) -> None: ...

    def shared_status_quick(self, server: SharedServer) -> Optional[bool]: ...


@runtime_checkable
class VisionChain(Protocol):
    """自带多档看图链的后端（``capabilities().vision_chain``）：现在实际在哪一档、那一档是谁。"""

    def vision_tier(self) -> int: ...

    def vision_detail(self) -> str: ...

    def vision_refresh(self) -> None: ...


@dataclass
class KnowledgeFrame:
    """知识库对话的一帧：``token``（正文增量）| ``busy``（在想 / 在调工具，只用来保活）。"""

    kind: str
    text: str = ""


@runtime_checkable
class KnowledgeHome(Protocol):
    """知识库就住在它里面的后端（``capabilities().native_knowledge``）。

    - 在线（``knowledge_online``）：问题原样交给它，它自己检索、自己答；
    - 不在线但有离线通道（``knowledge_offline``）：ops 先检索、拼好提示词，交给离线通道答；
    - 都不行：调用方退回全局智能体的纯文本生成。
    """

    def knowledge_online(self) -> bool: ...

    def knowledge_offline(self) -> bool: ...

    def knowledge_label(self) -> str: ...

    def knowledge_stream(self, question: str, session_id: str = "") -> AsyncIterator[KnowledgeFrame]: ...

    def knowledge_offline_stream(self, prompt: str, *, timeout: float) -> AsyncIterator[KnowledgeFrame]: ...

    def knowledge_answer(self, question: str) -> str: ...
