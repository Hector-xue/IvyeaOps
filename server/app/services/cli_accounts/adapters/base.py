"""账号适配器的协议：一家命令行的登录放在哪、怎么认账号、怎么登录。

服务层和切换逻辑只经这个协议做事，不认是哪一家（ADR-0064 / ADR-0073）。
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Protocol, runtime_checkable

from ...quota.model import Snapshot
from ..model import Identity


@runtime_checkable
class AccountAdapter(Protocol):
    id: str              # 和 quota 适配器同一个 id（找可执行文件、读额度都借它）
    label: str
    #: 网页登录的方式：code（打开链接登录后把验证码贴回来）| device（打开链接、输入页面上给的一次性码，
    #: 命令行自己等登录完成，不用贴回任何东西）
    login_kind: str
    #: 登录弹窗里多给的一句提示（这一家登录常见的卡点）；没有就空串
    login_hint: str

    def unsupported(self) -> str:
        """这台机器上做不了多账号的原因（比如登录存在系统钥匙串里）；能做回空串。"""
        ...

    def live_identity(self) -> Optional[Identity]:
        """当前生效的是哪个账号；没登录回 None。"""
        ...

    def slot_identity(self, slot: Path) -> Optional[Identity]:
        """一份副本里存的是哪个账号；副本不完整回 None。"""
        ...

    def capture(self, slot: Path) -> None:
        """把当前生效的登录原样存进副本（覆盖）。"""
        ...

    def install(self, slot: Path) -> None:
        """把副本里的登录装成当前生效的。"""
        ...

    def transfer(self, src: Path, dst: Path) -> None:
        """把一份副本里的登录搬到另一份副本（网页登录完成后，从临时目录收进账号库）。"""
        ...

    def login_argv(self, binary: str) -> List[str]:
        """在网页上登录新账号要起的命令（会打印授权链接、等验证码）。"""
        ...

    def parse_login(self, output: str) -> Optional[Dict[str, str]]:
        """从登录命令的输出里认出要给用户的东西：{url[, user_code]}；还没打印出来回 None。"""
        ...

    def slot_env(self, slot: Path) -> Dict[str, str]:
        """让命令行改用这份副本（登录到它、读它的额度）要设的环境变量。"""
        ...

    async def quota(self, binary: str, slot: Optional[Path]) -> Snapshot:
        """读额度：slot 为 None 读当前生效的那个账号。"""
        ...

    async def verify_live(self, binary: str) -> str:
        """切换后经命令行自己确认登录可用；没问题回空串，否则回原因。"""
        ...

    # ── 终端会话撞上限自动接着做（ADR-0074）：那一家支持「撞上限时跑一个能叫醒会话的钩子」才有 ──

    def hook_state(self, marker: str) -> Optional[bool]:
        """None = 这一家做不了；True/False = 设置里有没有登记 ops 的钩子（命令里带 marker 的那条）。"""
        ...

    def hook_install(self, command: str, marker: str) -> None:
        """在那一家的用户设置里登记钩子（先删掉旧的那条，其余设置原样保留）。"""
        ...

    def hook_remove(self, marker: str) -> None:
        ...
