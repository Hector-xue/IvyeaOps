"""Persist the generated Ops signing secret only on a dedicated new control mount."""
from pathlib import Path
import os
import secrets
import stat


def signing_key(data, control):
    path = control / "session.key"
    if not os.path.lexists(path):
        if any(data.iterdir()) or any(control.iterdir()):
            raise RuntimeError("缺少原签名配置，请保留数据卷和控制卷")
        value = secrets.token_hex(32)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        fd = os.open(control, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    st = path.lstat()
    if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.geteuid()
            or stat.S_IMODE(st.st_mode) != 0o600 or st.st_size != 64):
        raise RuntimeError("签名文件异常")
    key = path.read_text(encoding="ascii")
    if not all(ch in "0123456789abcdef" for ch in key):
        raise RuntimeError("签名内容异常")
    return key


if __name__ == "__main__":
    import sys
    os.environ["IVYEA_OPS_SECRET"] = signing_key(Path("/app/data"), Path("/app/control"))
    os.execv(sys.executable, [sys.executable, "-m", "ivyeaops_asgi", *sys.argv[1:]])
