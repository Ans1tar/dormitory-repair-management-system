"""Backup, offline restore and integrity inspection for the local application."""

import argparse
import json
import sqlite3
from pathlib import Path

from app.maintenance import backup_database, inspect_database, restore_database


def main():
    parser = argparse.ArgumentParser(description="云园申数据库维护")
    parser.add_argument(
        "--database",
        type=Path,
        default=Path(__file__).resolve().parent / "instance/dormitory.sqlite3",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    backup = commands.add_parser("backup", help="在线备份到新文件")
    backup.add_argument("--output", type=Path)
    restore = commands.add_parser("restore", help="停止服务后从备份恢复")
    restore.add_argument("source", type=Path)
    commands.add_parser("check", help="核对数据库完整性与业务记录")
    args = parser.parse_args()
    try:
        if args.command == "backup":
            result = {"backup": str(backup_database(args.database, args.output))}
        elif args.command == "restore":
            result = restore_database(args.source, args.database)
        else:
            result = inspect_database(args.database)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as error:
        parser.exit(1, f"维护失败：{error}\n")


if __name__ == "__main__":
    main()
