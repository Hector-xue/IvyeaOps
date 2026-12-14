"""多账号的数据形状。"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Optional


@dataclass
class Identity:
    """认出「是哪个账号」用的非机密信息。uid 是唯一依据，其余只给人看。"""
    uid: str
    email: str = ""
    org: str = ""


@dataclass
class Account:
    id: str                       # 本地编号（目录名），和对方的账号 UUID 无关
    provider: str                 # 哪家命令行（claude …）
    uid: str                      # 对方的账号 UUID：认账号只靠它
    email: str = ""               # 只存在本机；进页面 / 日志前打码
    name: str = ""                # 用户起的备注名
    added_at: float = 0.0
    quota: Optional[Dict[str, Any]] = None    # 最近一次读到的额度（quota.model.Snapshot.to_dict()）
    quota_at: float = 0.0
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Account":
        keys = cls.__dataclass_fields__.keys()
        return cls(**{k: v for k, v in d.items() if k in keys})
