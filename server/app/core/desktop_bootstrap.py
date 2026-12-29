"""First run on a private desktop. Never export credentials to other directories."""
import os
import secrets
import sys

import bcrypt


def _show(password):
    text = f"管理员 admin 的初始密码为 {password}\n请先安全保存，首次登录后请修改。此窗口只显示一次。"
    if sys.platform == "win32":
        import ctypes
        return ctypes.windll.user32.MessageBoxW(None, text, "IvyeaOps", 1) == 1
    from tkinter import messagebox
    return messagebox.askokcancel("IvyeaOps", text)


def initialize(env_file, supplied=None):
    if os.path.lexists(env_file):
        raise FileExistsError("已有配置，禁止覆盖")
    password = supplied or secrets.token_urlsafe(15)
    digest = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
    if not supplied and not _show(password):
        raise RuntimeError("已取消创建管理员，请重新启动")
    env_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(env_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write("IVYEA_OPS_HOST=127.0.0.1\nIVYEA_OPS_PORT=8001\nIVYEA_OPS_DEV=0\n"
                  f"IVYEA_OPS_SECRET={secrets.token_urlsafe(32)}\nIVYEA_OPS_USER=admin\n"
                  f"IVYEA_OPS_PASSWORD_HASH={digest}\nIVYEA_OPS_ALLOWED_ORIGINS=http://127.0.0.1:8001\n")
        out.flush()
        os.fsync(out.fileno())
