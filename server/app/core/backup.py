"""备份 / 校验 / 恢复。

**为什么现在必须做**：这个产品是自托管的，用户的数据全在他自己那台机器上，而
仓库里此前**一处备份逻辑都没有**——磁盘坏了或者换电脑，数据就没了。凭据静态加密
上线之后紧迫性又高了一档：``data/.master.key`` 成了单点，用户换机器时只拷
``data/`` 却漏掉这个**隐藏文件**，所有密钥就再也解不开。

四个设计取舍
------------
1. **用 SQLite 官方在线备份 API**（``conn.backup()``）而不是复制文件。WAL 模式下
   直接 cp 出来的 .sqlite3 可能缺最近的事务（数据在 -wal 里），而在线备份产出的
   是一致快照，且不用停服。备份包里也因此不需要 ``-wal`` / ``-shm``。
2. **分层**。data 目录实测 429MB，其中 terminal_history 一个就 45MB，还有大量
   生成的图片。默认只收"丢了就再也拿不回来"的那部分（各数据库 + 配置 + 技能）；
   体量大又可再生的（图片、日志）要显式 ``include_media`` 才带上。
3. **密钥要么带、要么不带，但绝不明文带**。给了备份口令就把主密钥用
   PBKDF2-HMAC-SHA256 派生的密钥加密后放进包里（能完整恢复）；没给口令就不放
   主密钥，manifest 里明确标注，恢复时告诉用户"密钥要重填"。
   另外：老装机 hub_settings 里可能还是**明文**凭据，进包前统一加密一遍，
   这样没有主密钥的包里就不存在任何可用的凭据。
4. **恢复先干跑**。默认 ``dry_run=True`` 只报告"会覆盖什么、版本对不对、包完不
   完整"，真正落地要显式再来一次。恢复是不可逆动作，不该一次点击就发生。
"""
from __future__ import annotations

import base64
import hashlib
from contextlib import closing
import io
import shutil
import threading
import json
import logging
import os
import sqlite3
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.core import companion_storage

logger = logging.getLogger("ivyea.core.backup")

MANIFEST = "manifest.json"
FORMAT_VERSION = 1
_WRITING = threading.Lock()

# 备份里不收的东西：-wal/-shm 由在线备份消化掉；日志、缓存、临时文件丢了无所谓。
_SKIP_SUFFIXES = ("-wal", "-shm", "-journal", ".log", ".tmp")
# 体量大且可再生 —— 只有 include_media 才带。
_MEDIA_DIRS = {"imagegen-jobs", "image_workspace", "listing_images",
               "listing_copy_images", "logs"}
# **任何情况下都不收**，include_media 也不行。备份包默认就落在 data/backups，
# 把它算进 media 的后果是：开了 include_media 之后，每个新备份都会把此前所有
# 备份装进去（体积指数级滚雪球），还会把**正在写的那个包自己**的半成品读进去
# —— 压缩流已经开着，文件就在磁盘上长。
_NEVER_BACKED_UP_DIRS = {"backups"}

_PBKDF2_ROUNDS = 240_000


# ── 口令派生 ────────────────────────────────────────────────────────────

def _derive(passphrase: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, _PBKDF2_ROUNDS, 32)


def _seal(passphrase: str, plaintext: bytes) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    salt, nonce = os.urandom(16), os.urandom(12)
    blob = AESGCM(_derive(passphrase, salt)).encrypt(nonce, plaintext, None)
    return base64.urlsafe_b64encode(salt + nonce + blob).decode("ascii")


def _unseal(passphrase: str, payload: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    raw = base64.urlsafe_b64decode(payload)
    salt, nonce, blob = raw[:16], raw[16:28], raw[28:]
    return AESGCM(_derive(passphrase, salt)).decrypt(nonce, blob, None)


# ── 备份 ────────────────────────────────────────────────────────────────

def _snapshot_db(src: Path, dest: Path) -> None:
    """在线备份：WAL 下直接 cp 会丢掉还在 -wal 里的事务。"""
    source = sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True, timeout=15.0)
    target = sqlite3.connect(str(dest))
    try:
        source.backup(target)
        if target.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise sqlite3.DatabaseError("快照完整性校验未通过")
    finally:
        target.close()
        source.close()


def _login_cache(parts) -> bool:
    """登录副本不可移植。保留业务快照、用量归档、撤权标记与只存哈希的审计库。"""
    name = parts[-1].casefold()
    return (companion_storage.reserved(name)
            or any(part.casefold() == "cli_accounts" for part in parts[:-1])
            or name.startswith(("lingxing_token.", "mcp_oauth.json.", "shared_layer_tokens.json."))
            or name in {"ivyeaops 登录信息.txt", "mcp_oauth.json", "shared_layer_tokens.json", "auth.json",
                        ".credentials.json", "credentials.json", "oauth_creds.json", ".env"})


def _backup_artifact(name: str) -> bool:
    return name.startswith("ivyea-ops-backup-") and name.endswith(".zip")


def _check_destination(src: Path, out: Path) -> None:
    """防止在用户目录投放全局备份。允许数据目录外、默认位置及专用导出目录。"""
    try:
        rel = out.resolve().relative_to(src.resolve())
    except ValueError:
        return
    if rel.parts and rel.parts[0] == "backups":
        return
    if (len(rel.parts) != 1 or rel.name.casefold() in {"users", "cli_accounts"}
            or (out.exists() and any(not (item.is_file() and _backup_artifact(item.name))
                                     for item in out.iterdir()))):
        raise ValueError("请使用数据目录外的独立备份目录或默认 backups 目录")


def _iter_payload(data_dir: Path, include_media: bool):
    """按实际文件过滤备份产物，不按本次输出路径剪掉业务子树。"""
    for path in sorted(data_dir.iterdir()):
        name = path.name
        if path.is_symlink() or (name.startswith(".") and name != ".master.key"):
            continue
        if name.endswith(_SKIP_SUFFIXES) or _backup_artifact(name) or _login_cache((name,)):
            continue
        if path.is_dir():
            if name in _NEVER_BACKED_UP_DIRS:
                continue
            if name.casefold() == "cli_accounts":
                continue
            if name in _MEDIA_DIRS and not include_media:
                continue
            for sub in sorted(path.rglob("*")):
                if (not sub.is_file() or sub.is_symlink() or sub.name.endswith(_SKIP_SUFFIXES)
                        or sub.name == ".master.key" or _backup_artifact(sub.name)
                        or "pending.zip" == sub.name):
                    continue
                rel = sub.relative_to(data_dir)
                if _login_cache(rel.parts) or any(d.startswith(".backup-") for d in rel.parts[:-1]):
                    continue
                if set(rel.parts[:-1]) & (_NEVER_BACKED_UP_DIRS | (set() if include_media else _MEDIA_DIRS)):
                    continue
                db = sub.suffix.lower() in (".sqlite3", ".sqlite", ".db")
                yield f"{'db' if db else 'files'}/{rel.as_posix()}", sub, "db" if db else "file"
        elif path.suffix.lower() in (".sqlite3", ".sqlite", ".db"):
            yield f"db/{name}", path, "db"
        elif name == ".master.key":
            continue          # 单独处理，见 create()
        elif path.is_file():
            yield f"files/{name}", path, "file"


def create(dest_dir=None, *, passphrase="", include_media=False, data_dir=None) -> Path:
    if not _WRITING.acquire(blocking=False):
        raise ValueError("已有备份正在生成，请稍后再试")
    try:
        return _create(dest_dir, passphrase=passphrase, include_media=include_media, data_dir=data_dir)
    finally:
        _WRITING.release()


def _stream(source, dest=None):
    digest = hashlib.sha256()
    size = 0
    while chunk := source.read(1024 * 1024):
        digest.update(chunk)
        size += len(chunk)
        if dest is not None:
            dest.write(chunk)
    return size, digest.hexdigest()


def _create(
    dest_dir: Optional[Path] = None,
    *,
    passphrase: str = "",
    include_media: bool = False,
    data_dir: Optional[Path] = None,
) -> Path:
    """生成一个备份包，返回它的路径。"""
    from app.core import hub_settings, secrets as _secrets
    from app.core.config import settings
    from app.core.version import app_version

    src = Path(data_dir) if data_dir is not None else Path(settings.data_dir)
    out_dir = Path(dest_dir) if dest_dir is not None else src / "backups"
    _check_destination(src, out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    prefix = "manual-" if include_media or passphrase else ""
    out = out_dir / f"ivyea-ops-backup-{prefix}{stamp}.zip"

    files = list(_iter_payload(src, include_media))
    # Credential helpers use the active root. Never mix a different source's
    # configuration with the current instance's encryption key.
    if src.resolve() != Path(settings.data_dir).resolve() and any(
            path.name.casefold() == "hub_settings.json" for _, path, _ in files):
        raise ValueError("备份配置必须使用对应实例的数据目录和主密钥")
    sizes = [path.stat().st_size for _, path, _ in files]
    peak = max((path.stat().st_size for _, path, kind in files if kind == "db"), default=0)
    if shutil.disk_usage(out_dir).free < sum(sizes) + peak + 64 * 1024 ** 2:
        raise ValueError("磁盘剩余空间不足以安全生成快照，请先归档旧备份或释放空间")
    entries: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix=".backup-", dir=out_dir) as tmp:
        tmpdir = Path(tmp)
        pending = tmpdir / "pending.zip"
        with zipfile.ZipFile(pending, "w", zipfile.ZIP_DEFLATED) as zf:
            for arcname, path, kind in files:
                staged = None
                if kind == "db":
                    staged = tmpdir / arcname
                    staged.parent.mkdir(parents=True, exist_ok=True)
                    _snapshot_db(path, staged)

                # 配置里的凭据统一加密后入包：老装机盘上可能还是明文，
                # 直接塞进备份就等于把密钥随备份一起发出去了。
                if path.name.casefold() == "hub_settings.json":
                    try:
                        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=hub_settings._unique_fields)
                        # 旧登记表可为数组或 JSON 字符串，凭据不在配置顶层。
                        accounts = data.get("lingxing_accounts")
                        if accounts:
                            rows = (json.loads(accounts, object_pairs_hook=hub_settings._unique_fields)
                                    if isinstance(accounts, str) else accounts)
                            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                                raise ValueError("账号登记表格式错误")
                            for row in rows:
                                if row.get("secret"):
                                    row["secret"] = _secrets.encrypt(row["secret"])
                            if isinstance(accounts, str):
                                data["lingxing_accounts"] = json.dumps(rows, ensure_ascii=False)
                        payload = json.dumps(_secrets.encrypt_mapping(data),
                                             ensure_ascii=False, indent=2).encode("utf-8")
                    except Exception as exc:  # noqa: BLE001
                        raise ValueError("设置加密失败，未替换旧备份") from exc

                    content = io.BytesIO(payload)
                else:
                    content = (staged or path).open("rb")
                with content, zf.open(arcname, "w", force_zip64=True) as dst:
                    length, digest = _stream(content, dst)
                if staged:
                    staged.unlink()
                entries.append({"path": arcname, "bytes": length, "sha256": digest})

            key_path = src / ".master.key"
            has_key = False
            if passphrase and key_path.is_file():
                # 有口令才带主密钥，且只带密文。
                zf.writestr("secrets/master.key.enc", _seal(passphrase, key_path.read_bytes()))
                has_key = True

            manifest = {
                "format": FORMAT_VERSION,
                "snapshot_check": True,
                "key_id": hashlib.sha256(key_path.read_bytes()).hexdigest() if key_path.is_file() else "",
                "app_version": app_version(),
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "created_ts": int(time.time()),
                "include_media": include_media,
                "master_key_included": has_key,
                "entries": entries,
                "total_bytes": sum(e["bytes"] for e in entries),
            }
            zf.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=2))

        verified = restore(pending, passphrase=passphrase, dry_run=True, data_dir=src)
        if not verified["ok"]:
            raise ValueError("备份恢复预检失败，未替换旧备份")
        pending.chmod(0o600)
        publish_new(pending, out)
    logger.info("备份完成 %s（%d 项，%.1f MB%s）", out.name, len(entries),
                manifest["total_bytes"] / 1048576,
                "，含主密钥" if has_key else "，未含主密钥")
    return out


def export_key(passphrase: str, data_dir: Optional[Path] = None) -> str:
    from app.core.config import settings
    key = (data_dir or settings.data_dir) / ".master.key"
    if not key.is_file() or len(passphrase.strip()) < 12:
        raise ValueError("需已有主密钥，且备份口令至少 12 个字符")
    return _seal(passphrase, key.read_bytes())


def prune(keep: int = 7, dest_dir: Optional[Path] = None,
          data_dir: Optional[Path] = None) -> int:
    """轮换日常快照，手动的媒体及带密钥备份由管理员另行归档。"""
    from app.core.config import settings

    src = Path(data_dir) if data_dir is not None else Path(settings.data_dir)
    out_dir = Path(dest_dir) if dest_dir is not None else src / "backups"
    if not out_dir.is_dir():
        return 0
    files = sorted(out_dir.glob("ivyea-ops-backup-[0-9]*.zip"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    removed = 0
    for old in files[max(0, keep):]:
        try:
            old.unlink()
            removed += 1
        except OSError as exc:
            logger.warning("删除旧备份失败 %s：%s", old.name, exc)
    return removed


# ── 校验 / 恢复 ─────────────────────────────────────────────────────────

def inspect(path: Path) -> dict:
    """读 manifest 并逐项校验 sha256。恢复前的"这个包能不能用"。"""
    report: dict[str, Any] = {"ok": False, "path": str(path), "problems": []}
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            if len(names) != len(zf.namelist()):
                report["problems"].append("备份包含同名文件")
            if MANIFEST not in names:
                report["problems"].append("缺少 manifest.json，这不是 IvyeaOps 备份包")
                return report
            manifest = json.loads(zf.read(MANIFEST).decode("utf-8"))
            report["manifest"] = manifest

            if int(manifest.get("format", 0)) > FORMAT_VERSION:
                report["problems"].append(
                    f"备份格式版本 {manifest.get('format')} 比当前程序（{FORMAT_VERSION}）新，"
                    "请先升级 IvyeaOps 再恢复")

            if not isinstance(manifest.get("entries"), list):
                raise ValueError("missing entries")
            corrupted = []
            for entry in manifest.get("entries", []):
                name = entry["path"]
                if not isinstance(name, str) or not isinstance(entry.get("bytes"), int):
                    raise ValueError("invalid entry")
                if name not in names:
                    corrupted.append(f"{name}（缺失）")
                    continue
                with zf.open(name) as content:
                    _, digest = _stream(content)
                if digest != entry["sha256"] or zf.getinfo(name).file_size != entry["bytes"]:
                    corrupted.append(f"{name}（校验和不符）")
            if corrupted:
                report["problems"].append("内容损坏：" + "、".join(corrupted[:10]))

            report["master_key_included"] = bool(manifest.get("master_key_included"))
            if report["master_key_included"] and "secrets/master.key.enc" not in names:
                report["problems"].append("加密主密钥文件缺失")
            if not report["master_key_included"]:
                report["problems"].append(
                    "包里没有主密钥（备份时未设口令）——恢复后各处 API 密钥需要重填")
    except (OSError, zipfile.BadZipFile, ValueError, KeyError, AttributeError, TypeError, RuntimeError) as exc:
        report["problems"].append(f"无法读取备份包：{type(exc).__name__}")
        return report

    # 只有"缺主密钥"这一条不算致命：它是提醒，不是错误。
    fatal = [p for p in report["problems"] if not p.startswith("包里没有主密钥")]
    report["ok"] = not fatal
    return report


def publish_new(ready: Path, target: Path) -> None:
    """Publish a complete, verified archive without replacing an existing name."""
    with ready.open("rb+") as source:
        os.fsync(source.fileno())
    # Both paths are on the same filesystem. Fail safely on unsupported media.
    os.link(ready, target)
    _sync_directory(target.parent)


def _sync_directory(path):
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def restore(
    path: Path,
    *,
    passphrase: str = "",
    dry_run: bool = True,
    data_dir: Optional[Path] = None,
    sealed_key: str = "",
) -> dict:
    """恢复备份。**默认只干跑**。

    干跑报告"会覆盖哪些文件、包完不完整、密钥能不能解开"，真正落地要显式
    ``dry_run=False`` 再来一次 —— 恢复是不可逆的，不该一次点击就发生。
    """
    from app.core.config import settings

    target = Path(data_dir) if data_dir is not None else Path(settings.data_dir)
    report = inspect(path)
    report["dry_run"] = dry_run
    report["data_dir"] = str(target)
    if not report["ok"]:
        return report

    with zipfile.ZipFile(path) as zf:
        manifest = report["manifest"]
        will_overwrite = []
        report["skipped_login_caches"] = 0
        for entry in manifest.get("entries", []):
            if _login_cache(entry["path"].split("/")):
                report["skipped_login_caches"] += 1
                continue
            dest = _dest_for(target, entry["path"])
            if dest is not None and dest.exists():
                will_overwrite.append(str(dest.relative_to(target.resolve())))
        report["will_overwrite"] = will_overwrite

        if manifest.get("master_key_included") or sealed_key:
            if not passphrase:
                report["ok"] = False
                report["problems"].append("这个包里的主密钥是加密的，需要提供备份口令")
                return report
            try:
                payload = zf.read("secrets/master.key.enc").decode("ascii") if manifest.get("master_key_included") else sealed_key
                key_bytes = _unseal(passphrase, payload)
                if len(base64.urlsafe_b64decode(key_bytes.strip())) != 32:
                    raise ValueError("主密钥格式错误")
                if sealed_key and not manifest.get("master_key_included"):
                    if not manifest.get("key_id") or hashlib.sha256(key_bytes).hexdigest() != manifest["key_id"]:
                        raise ValueError("独立密钥不匹配")
                    report["problems"] = [p for p in report["problems"] if not p.startswith("包里没有主密钥")]
                    report["independent_key"] = True
            except Exception:  # noqa: BLE001 — 口令错和包损坏对用户是同一件事
                report["ok"] = False
                report["problems"].append("备份口令不对，或主密钥部分已损坏")
                return report
        else:
            key_bytes = None

        report["quarantined"] = True
        report["requires_empty_target"] = True
        if dry_run:
            report["restored"] = 0
            return report

        try:
            # A quarantine marker below an active root is invisible to its service.
            # A new, empty configured root itself remains valid for offline migration.
            active = Path(settings.data_dir).resolve()
            real = target.resolve()
            if active in real.parents or real in active.parents:
                raise ValueError("恢复目录不得包含运行目录或位于其内部")
            from app.core.writer import _anchor
            if os.path.lexists(real.parent / ".ivyea-current") or os.path.lexists(_anchor(real)):
                raise ValueError("恢复目录已有安装或受管代次，请另外选择离线目录")
            if target.is_symlink() or (target.exists() and any(target.iterdir())):
                raise FileExistsError("目标非空")
            target.parent.mkdir(parents=True, exist_ok=True)
            # Never unpack into the working database. Even interrupted staging is quarantined.
            with tempfile.TemporaryDirectory(prefix=".restore-", dir=target.parent) as temp:
                stage = Path(temp)
                tree = stage / "data"
                tree.mkdir(mode=0o700)
                marker = ".restore-quarantine"
                with (tree / marker).open("x", encoding="ascii") as output:
                    output.write("offline review required\n")
                    output.flush()
                    os.fsync(output.fileno())
                _sync_directory(tree)
                if json.loads(zf.read(MANIFEST)) != manifest:
                    raise ValueError("备份已变更")
                for entry in manifest["entries"]:
                    name = entry["path"]
                    parts = name.split("/")
                    if (parts[0] not in ("db", "files") or len(parts) < 2
                            or any(x in ("", ".", "..") or x.endswith((".", " ")) or ":" in x
                                   or "\\" in x for x in parts)
                            or parts[-1].lower() in (".master.key", ".login-grants.sqlite3", marker)
                            or parts[-1].lower().endswith(("-shm", "-wal", "-journal"))):
                        raise ValueError("无效路径")
                    if _login_cache(parts):
                        continue
                    dest = _dest_for(tree, name)
                    if dest is None:
                        raise ValueError("无效目标")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(name) as content, dest.open("xb") as output:
                        if _stream(content, output) != (entry["bytes"], entry["sha256"]):
                            raise ValueError("还原校验失败")
                        output.flush()
                        os.fsync(output.fileno())
                    if dest.name.casefold() == "hub_settings.json":
                        from app.core import hub_settings
                        config = json.loads(dest.read_text("utf-8"), object_pairs_hook=hub_settings._unique_fields)
                        if not isinstance(config, dict):
                            raise ValueError("配置文件不是对象")
                    if dest.suffix.lower() in (".sqlite3", ".sqlite", ".db"):
                        with closing(sqlite3.connect(dest.as_uri() + "?immutable=1", uri=True)) as db:
                            if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                                raise ValueError("数据库损坏")

                if key_bytes is not None:
                    if manifest.get("key_id") and hashlib.sha256(key_bytes).hexdigest() != manifest["key_id"]:
                        raise ValueError("密钥归属不一致")
                    with (tree / ".master.key").open("xb") as output:
                        os.chmod(output.name, 0o600)
                        output.write(key_bytes)
                        output.flush()
                        os.fsync(output.fileno())
                # The package can predate the history protocol. Old services do
                # not understand quarantine markers, so fence the files too.
                from app.core import history_storage
                try:
                    history_storage.protect_existing(tree)
                except history_storage.HistoryUnavailable as exc:
                    raise ValueError("历史库版本或保护状态异常") from exc
                # POSIX rename cannot replace a non-empty directory. Windows cannot
                # rename over an empty directory: claim the marker exclusively first.
                if os.name == "nt" and target.exists():
                    if any(target.iterdir()):
                        raise FileExistsError
                    (tree / marker).rename(target / marker)
                    for child in tree.iterdir():
                        child.rename(target / child.name)
                else:
                    if os.name != "nt":
                        for directory, _, _ in os.walk(tree, topdown=False):
                            _sync_directory(directory)
                    tree.rename(target)
                    _sync_directory(target.parent)
                report["restored"] = len(manifest["entries"]) - report["skipped_login_caches"]
        except (OSError, ValueError, KeyError, zipfile.BadZipFile, sqlite3.Error, RuntimeError) as exc:
            report["ok"] = False
            report["problems"].append(
                "请使用独立空目录，保留原件及失败副本，核对磁盘、权限和包内容后重试：" + type(exc).__name__)
    return report


def _dest_for(target: Path, arcname: str) -> Optional[Path]:
    """把归档内路径映射回 data 目录，并挡住 zip 路径穿越。"""
    if arcname.startswith("db/"):
        rel = arcname[len("db/"):]
    elif arcname.startswith("files/"):
        rel = arcname[len("files/"):]
    else:
        return None
    dest = (target / rel).resolve()
    root = target.resolve()
    # zip 里的 ../ 是经典的解压穿越写法，别人给的备份包不能无条件信。
    if dest != root and not str(dest).startswith(str(root) + os.sep):
        logger.warning("备份包里有越界路径，已跳过：%s", arcname)
        return None
    return dest
