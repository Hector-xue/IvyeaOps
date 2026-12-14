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

    def slot_env(self, slot: Path) -> Dict[str, str]:
        """让命令行改用这份副本（登录到它、读它的额度）要设的环境变量。"""
        ...

    async def quota(self, binary: str, slot: Optional[Path]) -> Snapshot:
        """读额度：slot 为 None 读当前生效的那个账号。"""
        ...

    async def verify_live(self, binary: str) -> str:
        """切换后经命令行自己确认登录可用；没问题回空串，否则回原因。"""
        ...
