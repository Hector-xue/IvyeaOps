"""First run on a private desktop. Never export credentials to other directories."""
import os
import secrets
import sys

import bcrypt


def _show(password):
    if sys.platform == "win32":
        from launcher.windows import enable_dpi
        enable_dpi()
    import tkinter as tk
    from tkinter import ttk
    root = tk.Tk()
    root.withdraw()
    root.title("IvyeaOps  ·  首次登录")
    root.resizable(False, False)
    panel = tk.Frame(root, bg="white", padx=26, pady=22)
    panel.pack(fill="both", expand=True)
    font = "Microsoft YaHei UI" if sys.platform == "win32" else "TkDefaultFont"

    def label(text, row, **style):
        widget = tk.Label(panel, text=text, bg="white", anchor="w", justify="left", **style)
        widget.grid(row=row, column=0, columnspan=3, sticky="ew", pady=(0, 7))
        return widget

    label("保存管理员登录信息", 0, fg="#14251e", font=(font, 15, "bold"))
    label("初始密码只显示一次。请保存到密码管理器，登录后修改。", 1, fg="#496256", font=(font, 10))
    note = label("不会在桌面生成明文密码文件。", 5, fg="#496256", font=(font, 10))
    accepted = False

    def copy(value, name):
        try:
            root.clipboard_clear()
            root.clipboard_append(value)
            note.configure(text=name + "已复制。粘贴后请清理剪贴板。", fg="#116239")
        except tk.TclError:
            note.configure(text="复制失败，请显示密码后选中文字并手动复制。", fg="#9c4119")

    def row(index, name, value):
        tk.Label(panel, text=name, bg="white", fg="#14251e", font=(font, 10)).grid(row=index, column=0, sticky="w")
        entry = ttk.Entry(panel, width=25, font=("Consolas", 12), exportselection=False)
        entry.insert(0, value)
        entry.configure(state="readonly")
        entry.grid(row=index, column=1, padx=12, ipady=4, pady=6, sticky="ew")
        ttk.Button(panel, text="复制" + name, command=lambda: copy(value, name)).grid(row=index, column=2, sticky="ew")
        return entry

    row(2, "账号", "admin")
    secret = row(3, "密码", password)
    secret.configure(show="•")
    visible = tk.BooleanVar(root)
    tk.Checkbutton(panel, text="显示密码", variable=visible, bg="white", anchor="w",
                   command=lambda: secret.configure(show="" if visible.get() else "•")).grid(
                       row=4, column=1, sticky="w", padx=8, pady=(0, 12))

    def confirm():
        nonlocal accepted
        accepted = True
        root.destroy()

    ttk.Button(panel, text="取消", command=root.destroy).grid(row=6, column=0, sticky="w", pady=(10, 0))
    ttk.Button(panel, text="已保存，继续启动", command=confirm).grid(row=6, column=1, columnspan=2, sticky="e", pady=(10, 0))
    root.bind("<Escape>", lambda _: root.destroy())
    panel.columnconfigure(1, weight=1)
    root.update_idletasks()
    root.geometry(f"+{max(0,(root.winfo_screenwidth()-root.winfo_reqwidth())//2)}+{max(0,(root.winfo_screenheight()-root.winfo_reqheight())//3)}")
    root.deiconify()
    root.mainloop()
    return accepted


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
