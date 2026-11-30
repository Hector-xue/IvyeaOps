"""邮箱服务商识别：用户只填邮箱地址 + 授权码，收发服务器由这里推出来。

推断顺序
--------
1. 认识的后缀（qq.com / 163.com / gmail.com …）直接给。
2. 企业邮箱（自己的域名）：查 MX 记录，按 MX 指向哪家推（MX 是 qq.com → 腾讯企业邮，
   是 mxhichina / aliyun → 阿里企业邮……）。
3. 都推不出来：返回 provider=unknown，界面让用户在「高级」里手填服务器。

微软系（outlook / hotmail / live / Microsoft 365）**不支持**：微软已经停用 IMAP 的
密码登录，只能走 OAuth 授权，要单独注册应用 —— 放在第二期，这里明说不支持，
而不是让用户填完授权码再报一个看不懂的 AUTHENTICATE failed。

查 MX 不引入新依赖：有 dig 用 dig，没有就 nslookup（Windows 自带）。查不到不算错，
只是推断不出来。
"""
from __future__ import annotations

import re
import shutil
import subprocess
import time
from typing import Any, Dict, List, Optional

# 每家：收信服务器、发信服务器、发信是否直接 SSL（465 / 994）还是 STARTTLS（587）、
# 授权码怎么拿。
_P: Dict[str, Dict[str, Any]] = {
    "qq": {"label": "QQ 邮箱", "imap": ("imap.qq.com", 993), "smtp": ("smtp.qq.com", 465, True),
           "hint": "QQ 邮箱网页版 → 设置 → 账号 → 开启「IMAP/SMTP 服务」→ 按提示发短信后生成授权码。"},
    "exmail": {"label": "腾讯企业邮", "imap": ("imap.exmail.qq.com", 993), "smtp": ("smtp.exmail.qq.com", 465, True),
               "hint": "腾讯企业邮 → 设置 → 客户端设置 → 开启 IMAP/SMTP；开了安全登录的要在「微信绑定 → 客户端专用密码」生成一个。"},
    "163": {"label": "网易 163 邮箱", "imap": ("imap.163.com", 993), "smtp": ("smtp.163.com", 465, True),
            "hint": "163 邮箱网页版 → 设置 → POP3/SMTP/IMAP → 开启 IMAP/SMTP 服务 → 新增授权密码。"},
    "126": {"label": "网易 126 邮箱", "imap": ("imap.126.com", 993), "smtp": ("smtp.126.com", 465, True),
            "hint": "126 邮箱网页版 → 设置 → POP3/SMTP/IMAP → 开启 IMAP/SMTP 服务 → 新增授权密码。"},
    "yeah": {"label": "网易 yeah.net", "imap": ("imap.yeah.net", 993), "smtp": ("smtp.yeah.net", 465, True),
             "hint": "yeah.net 网页版 → 设置 → POP3/SMTP/IMAP → 开启 IMAP/SMTP 服务 → 新增授权密码。"},
    "qiye163": {"label": "网易企业邮", "imap": ("imap.qiye.163.com", 993), "smtp": ("smtp.qiye.163.com", 994, True),
                "hint": "网易企业邮 → 设置 → 客户端设置 → 开启 IMAP/SMTP；开了客户端授权码的填授权码。"},
    "aliyun": {"label": "阿里邮箱", "imap": ("imap.aliyun.com", 993), "smtp": ("smtp.aliyun.com", 465, True),
               "hint": "阿里邮箱网页版 → 设置 → POP3/SMTP/IMAP → 开启 IMAP/SMTP；填登录密码或三方客户端安全密码。"},
    "qiyealiyun": {"label": "阿里企业邮", "imap": ("imap.qiye.aliyun.com", 993), "smtp": ("smtp.qiye.aliyun.com", 465, True),
                   "hint": "阿里企业邮 → 设置 → 账户与安全 → 三方客户端安全密码，生成一个填进来。"},
    "feishu": {"label": "飞书邮箱", "imap": ("imap.feishu.cn", 993), "smtp": ("smtp.feishu.cn", 465, True),
               "hint": "飞书邮箱 → 设置 → 第三方客户端 → 开启 IMAP/SMTP → 生成专用密码。"},
    "gmail": {"label": "Gmail", "imap": ("imap.gmail.com", 993), "smtp": ("smtp.gmail.com", 465, True),
              "hint": "Google 账号 → 安全性 → 开启两步验证 → 「应用专用密码」生成一个 16 位密码填进来（不是登录密码）。"},
    "icloud": {"label": "iCloud 邮件", "imap": ("imap.mail.me.com", 993), "smtp": ("smtp.mail.me.com", 587, False),
               "hint": "appleid.apple.com → 登录与安全 → App 专用密码，生成一个填进来。"},
    "yahoo": {"label": "Yahoo 邮箱", "imap": ("imap.mail.yahoo.com", 993), "smtp": ("smtp.mail.yahoo.com", 465, True),
              "hint": "Yahoo 账号安全 → 生成应用密码，填进来（不是登录密码）。"},
    "zoho": {"label": "Zoho Mail", "imap": ("imap.zoho.com", 993), "smtp": ("smtp.zoho.com", 465, True),
             "hint": "Zoho Mail → 设置 → 邮件账户 → 开启 IMAP；开了两步验证的要生成应用专用密码。"},
    "sina": {"label": "新浪邮箱", "imap": ("imap.sina.com", 993), "smtp": ("smtp.sina.com", 465, True),
             "hint": "新浪邮箱 → 设置 → 客户端 POP/IMAP/SMTP → 开启 IMAP/SMTP 服务，按提示获取授权码。"},
    "139": {"label": "139 邮箱", "imap": ("imap.139.com", 993), "smtp": ("smtp.139.com", 465, True),
            "hint": "139 邮箱 → 设置 → 客户端设置 → 开启 IMAP/SMTP，按提示获取授权码。"},
}

_MICROSOFT_HINT = ("微软邮箱（Outlook / Hotmail / Microsoft 365）已经停用密码收信，只能走微软账号授权登录，"
                   "这一版还不支持。可以先换一个 QQ / 163 / Gmail / 企业邮箱。")

_BY_DOMAIN: Dict[str, str] = {
    "qq.com": "qq", "foxmail.com": "qq", "vip.qq.com": "qq",
    "163.com": "163", "vip.163.com": "163", "126.com": "126", "yeah.net": "yeah",
    "aliyun.com": "aliyun",
    "gmail.com": "gmail", "googlemail.com": "gmail",
    "icloud.com": "icloud", "me.com": "icloud", "mac.com": "icloud",
    "yahoo.com": "yahoo", "yahoo.co.jp": "yahoo",
    "zoho.com": "zoho", "zohomail.com": "zoho",
    "sina.com": "sina", "sina.cn": "sina", "139.com": "139",
}
_MICROSOFT_DOMAINS = {"outlook.com", "hotmail.com", "live.com", "msn.com", "outlook.cn", "live.cn",
                      "hotmail.co.uk", "outlook.jp", "hotmail.co.jp"}

# MX 指向 → 哪家。顺序有关：越具体的越靠前。
_MX_RULES: List[tuple[str, str]] = [
    ("exmail.qq.com", "exmail"), ("mxbiz", "exmail"),          # mxbiz1.qq.com / mxbiz2.qq.com
    ("qiye.163.com", "qiye163"), ("ym.163.com", "qiye163"),
    ("qiye.aliyun.com", "qiyealiyun"), ("mxhichina.com", "qiyealiyun"),
    ("feishu.cn", "feishu"), ("larksuite.com", "feishu"),
    ("google.com", "gmail"), ("googlemail.com", "gmail"),
    ("zoho.", "zoho"),
    ("protection.outlook.com", "microsoft"), ("outlook.com", "microsoft"),
    # 自有域名的 MX 指到 qq.com（mx1.qq.com 之类）也是腾讯企业邮：个人 QQ 邮箱只有
    # @qq.com / @foxmail.com，上面按后缀就认掉了，走到这里的一定是企业域名。
    ("qq.com", "exmail"),
]

_mx_cache: Dict[str, tuple[float, List[str]]] = {}


def _domain(address: str) -> str:
    a = (address or "").strip().lower()
    return a.rsplit("@", 1)[1] if "@" in a else ""


def lookup_mx(domain: str, timeout: float = 6.0) -> List[str]:
    """MX 主机名列表（按优先级）。查不到 / 没有工具 → 空列表。结果缓存一小时。"""
    domain = (domain or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", domain):
        return []
    hit = _mx_cache.get(domain)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    from app.core.proc import no_window_kwargs
    hosts: List[tuple[int, str]] = []
    try:
        if shutil.which("dig"):
            out = subprocess.run(["dig", "+short", "MX", domain], capture_output=True, text=True,
                                 timeout=timeout, **no_window_kwargs()).stdout
            for line in out.splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[0].isdigit():
                    hosts.append((int(parts[0]), parts[1].rstrip(".").lower()))
        elif shutil.which("nslookup"):
            out = subprocess.run(["nslookup", "-type=mx", domain], capture_output=True, text=True,
                                 timeout=timeout, **no_window_kwargs()).stdout
            for m in re.finditer(r"preference\s*=\s*(\d+),\s*mail exchanger\s*=\s*(\S+)", out, re.I):
                hosts.append((int(m.group(1)), m.group(2).rstrip(".").lower()))
            # 有的 nslookup 输出是「mail exchanger = 10 mx.example.com.」
            for m in re.finditer(r"mail exchanger\s*=\s*(\d+)\s+(\S+)", out, re.I):
                hosts.append((int(m.group(1)), m.group(2).rstrip(".").lower()))
    except Exception:  # noqa: BLE001 —— 查不到就是推断不出来，不是错误
        hosts = []
    result = [h for _, h in sorted(set(hosts))]
    _mx_cache[domain] = (time.time(), result)
    return result


def _pack(key: str, via: str) -> Dict[str, Any]:
    p = _P[key]
    return {
        "supported": True, "provider": key, "label": p["label"], "via": via,
        "imap_host": p["imap"][0], "imap_port": p["imap"][1],
        "smtp_host": p["smtp"][0], "smtp_port": p["smtp"][1], "smtp_ssl": p["smtp"][2],
        "hint": p["hint"],
    }


def detect(address: str, mx: Optional[List[str]] = None) -> Dict[str, Any]:
    """按地址推服务器。`mx` 给了就不再去查（测试用）。"""
    dom = _domain(address)
    if not dom:
        return {"supported": False, "provider": "", "label": "", "via": "",
                "hint": "先填完整的邮箱地址。"}
    if dom in _MICROSOFT_DOMAINS:
        return {"supported": False, "provider": "microsoft", "label": "微软邮箱", "via": "domain",
                "hint": _MICROSOFT_HINT}
    if dom in _BY_DOMAIN:
        return _pack(_BY_DOMAIN[dom], "domain")
    hosts = lookup_mx(dom) if mx is None else mx
    for host in hosts:
        for needle, key in _MX_RULES:
            if needle in host:
                if key == "microsoft":
                    return {"supported": False, "provider": "microsoft", "label": "Microsoft 365 企业邮箱",
                            "via": "mx", "hint": _MICROSOFT_HINT}
                return _pack(key, "mx")
    return {"supported": True, "provider": "unknown", "label": "", "via": "",
            "imap_host": "", "imap_port": 993, "smtp_host": "", "smtp_port": 465, "smtp_ssl": True,
            "hint": f"认不出 {dom} 是哪家的邮箱：点开「高级」，把收信（IMAP）和发信（SMTP）服务器填上，"
                    "一般在邮箱的「设置 → 客户端」里能查到。"}


def resolve(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """实际要连的服务器：用户在「高级」里手填的优先，没填用推断的。"""
    det = detect(str(cfg.get("mail_address") or ""))
    imap_host = str(cfg.get("mail_imap_host") or "").strip() or det.get("imap_host", "")
    smtp_host = str(cfg.get("mail_smtp_host") or "").strip() or det.get("smtp_host", "")
    imap_port = int(cfg.get("mail_imap_port") or 0) or int(det.get("imap_port") or 993)
    smtp_port = int(cfg.get("mail_smtp_port") or 0) or int(det.get("smtp_port") or 465)
    # 手填了端口就按端口推：587 是 STARTTLS，其余（465 / 994）直接 SSL。
    smtp_ssl = smtp_port != 587 if cfg.get("mail_smtp_port") else bool(det.get("smtp_ssl", True))
    return {**det, "imap_host": imap_host, "imap_port": imap_port,
            "smtp_host": smtp_host, "smtp_port": smtp_port, "smtp_ssl": smtp_ssl}
