#!/usr/bin/env python3
"""换机器搬家：在老机器上打包，在新机器上还原。

    # 老机器（建议设口令：不设的话主密钥不会随包走，还原后要重填所有 API 密钥）
    python scripts/migrate.py export --passphrase '你的口令' --out ~/ivyea-backup.zip

    # 新机器 —— 先看会发生什么，确认无误再执行
    python scripts/migrate.py import ~/ivyea-backup.zip --passphrase '你的口令'
    python scripts/migrate.py import ~/ivyea-backup.zip --passphrase '你的口令' --into ~/ivyea-offline --yes

**为什么不直接 cp 整个 data 目录**：三个原因，每一个都足以让手工拷贝出问题。

1. ``data/`` 实测 429MB，其中大头是可再生的图片和日志；
2. WAL 模式下直接复制 ``.sqlite3`` 会丢掉还在 ``-wal`` 里的事务，拷过去的库可能
   缺最近的数据 —— 而且这种缺失不报错，你要过很久才发现；
3. ``data/.master.key`` 是**隐藏文件**，是解开所有 API 密钥的钥匙，手工拷极容易漏。
   漏了之后所有集成都得重填，而且现象是"密钥莫名其妙失效"，很难联想到原因。

这个脚本走的是和设置页同一套备份/恢复逻辑（``app/core/backup.py``），
Windows / macOS / Linux 三向互通。
"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))


def _human(n: int) -> str:
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{n / 1024:.0f} KB"


def cmd_export(args: argparse.Namespace) -> int:
    from app.core import backup

    if not args.passphrase:
        print("⚠ 没设口令：主密钥不会进包，还原后需要重新填写所有 API 密钥。")
        print("  想要完整还原，加上 --passphrase '你的口令'。\n")

    from app.core.config import settings
    target = Path(args.out) if args.out else None
    if target:
        root = Path(settings.data_dir).resolve()
        parent = target.parent.resolve()
        if (target.exists() or target.is_symlink() or parent == root
                or (root in parent.parents and parent != root / "backups")):
            print("请指定独立目录中的新文件，不能覆盖现有文件或写入运行目录。")
            return 1
    try:
        path = backup.create(dest_dir=target.parent if target else None,
                             passphrase=args.passphrase, include_media=args.include_media)
        if target and target != path:
            backup.publish_new(path, target)
            path.unlink()
            path = target
    except (ValueError, OSError, RuntimeError):
        print("导出未确认，请检查存储、配置和目标重名情况，保留原备份。")
        return 1

    report = backup.inspect(path)
    print(f"✓ 已导出 {path}（{_human(path.stat().st_size)}，"
          f"{len(report.get('manifest', {}).get('entries', []))} 项）")
    print(f"  含主密钥：{'是' if report.get('master_key_included') else '否'}")
    print("\n把这个文件拷到新机器，然后在那边执行：")
    print(f"  python scripts/migrate.py import {path.name}"
          + (" --passphrase '你的口令'" if args.passphrase else ""))
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    from app.core import backup

    path = Path(args.archive)
    if not path.is_file():
        print(f"✗ 找不到备份包：{path}")
        return 1

    if args.into:
        from app.core.config import settings
        root = Path(settings.data_dir).resolve()
        target = args.into.resolve()
        if root == target or root in target.parents or target in root.parents:
            print("请使用与运行数据目录相互独立的空目录。")
            return 1

    sealed = ""
    if args.key_file:
        try:
            with Path(args.key_file).open("r", encoding="ascii") as key:
                sealed = key.read(2049).strip()
            if not sealed or len(sealed) > 2048:
                raise ValueError
        except (OSError, ValueError):
            print("无法读取独立加密密钥文件，请使用数据健康中心下载的 .enc 文件。")
            return 1
        if not args.passphrase:
            args.passphrase = getpass.getpass("密钥保护口令（输入不会显示） ")
    report = backup.restore(path, passphrase=args.passphrase, sealed_key=sealed, dry_run=not args.yes,
                            data_dir=args.into)
    for problem in report.get("problems", []):
        print(f"  · {problem}")

    if not report.get("ok"):
        print("✗ 这个包现在不能用（见上面的说明）")
        return 1

    if not args.yes:
        overwrite = report.get("will_overwrite") or []
        print(f"\n干跑结果：恢复到 {report['data_dir']}")
        print(f"  将写入 {len(report.get('manifest', {}).get('entries', []))} 个文件")
        if overwrite:
            print(f"  其中 {len(overwrite)} 个与现有文件冲突，实际恢复会被阻止：")
            for name in overwrite[:12]:
                print(f"    - {name}")
            if len(overwrite) > 12:
                print(f"    …… 另外 {len(overwrite) - 12} 个")
        print("只可在独立空目录恢复。用 --into 指定目录，核对后加 --yes。")
        return 0

    print(f"✓ 已恢复 {report['restored']} 个文件到 {report['data_dir']}")
    print("  恢复副本已隔离。仅供离线核对，须复核归属、授权与未完成任务，禁止直接启动。")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="IvyeaOps 换机器搬家",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    export = sub.add_parser("export", help="在老机器上打包")
    export.add_argument("--passphrase", default="",
                        help="备份口令。设了才会把主密钥（加密后）打进包里")
    export.add_argument("--out", default="", help="输出文件路径")
    export.add_argument("--include-media", action="store_true",
                        help="连图片等可再生内容一起打包（包会大很多）")
    export.set_defaults(func=cmd_export)

    imp = sub.add_parser("import", help="在新机器上还原")
    imp.add_argument("archive", help="备份包路径")
    imp.add_argument("--into", type=Path, help="独立空目录，用于离线核对")
    imp.add_argument("--passphrase", default="")
    imp.add_argument("--key-file", default="", help="数据健康中心单独导出的加密密钥文件，未传口令时交互输入")
    imp.add_argument("--yes", action="store_true",
                     help="只恢复到空目录。不加则只做干跑，列出现有文件冲突")
    imp.set_defaults(func=cmd_import)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
