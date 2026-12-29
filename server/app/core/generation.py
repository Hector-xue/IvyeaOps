"""Shared content and filesystem identity of an offline, local Linux data tree."""
import hashlib
import json
import stat


def fingerprint(root):
    h = hashlib.sha256()

    def visit(directory):
        for path in sorted(directory.iterdir()):
            s = path.lstat()
            row = (s.st_ino, s.st_mode, s.st_size, s.st_ctime_ns)
            content = None
            if stat.S_ISREG(s.st_mode) and s.st_nlink == 1:
                file_hash = hashlib.sha256()
                with path.open("rb") as f:
                    for block in iter(lambda: f.read(1024 * 1024), b""):
                        file_hash.update(block)
                content = file_hash.hexdigest()
            elif not stat.S_ISDIR(s.st_mode):
                raise RuntimeError("unexpected entry at checkpoint")
            h.update(json.dumps([str(path.relative_to(root)), row, content]).encode("ascii"))
            if content is None:
                visit(path)

    visit(root)
    return h.hexdigest()
