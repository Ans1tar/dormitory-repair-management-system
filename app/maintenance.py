"""SQLite online backup and offline, checked, recoverable restore operations."""

import os
import shutil
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

BUSINESS_TABLES = (
    "app_user",
    "dorm_room",
    "fault_category",
    "worker_category",
    "repair_ticket",
    "completion_record",
    "confirmation_record",
    "ticket_event",
    "audit_log",
)


def stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")


@contextmanager
def database_lock(path: Path):
    """Share an OS lock between the supported server entry point and offline restore."""
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(path.suffix + ".lock")
    with lock_path.open("a+b") as file:
        file.seek(0, 2)
        if file.tell() == 0:
            file.write(b"0")
            file.flush()
        file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RuntimeError("数据库正在被服务使用，请停止服务后再执行。") from error
        try:
            yield
        finally:
            file.seek(0)
            if os.name == "nt":
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(file.fileno(), fcntl.LOCK_UN)


def inspect_database(path: Path) -> dict:
    """Check integrity, foreign keys and business consistency without altering the file."""
    path = Path(path).resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as database:
        if database.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("备份未通过数据库完整性检查。")
        if database.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("备份存在外键错误。")
        counts = {
            table: database.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in BUSINESS_TABLES
        }
        tables = {
            row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        for table in ("ticket_assignment", "ticket_rating", "ticket_photo"):
            if table in tables:
                counts[table] = database.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        invalid = database.execute("""SELECT COUNT(*) FROM repair_ticket t
          LEFT JOIN completion_record c ON c.ticket_id = t.id
          LEFT JOIN confirmation_record f ON f.ticket_id = t.id
          WHERE (t.status IN ('OPEN', 'IN_PROGRESS','WITHDRAWN','REJECTED') AND (c.ticket_id IS NOT NULL OR f.ticket_id IS NOT NULL))
             OR (t.status = 'PENDING_CONFIRM' AND (c.ticket_id IS NULL OR f.ticket_id IS NOT NULL))
             OR (t.status = 'COMPLETED' AND (c.ticket_id IS NULL OR f.ticket_id IS NULL))""").fetchone()[
            0
        ]
        if invalid:
            raise ValueError("备份中的工单状态与过程记录不一致。")
        accounts = [
            tuple(row)
            for row in database.execute(
                "SELECT id, login_name, role, enabled, room_id FROM app_user ORDER BY id"
            )
        ]
        audit_count = database.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
        workers = [
            tuple(row)
            for row in database.execute(
                "SELECT id, student_id, worker_id, status, version FROM repair_ticket ORDER BY id"
            )
        ]
        return {
            "counts": counts,
            "accounts": accounts,
            "audit_count": audit_count,
            "tickets": workers,
        }


def backup_database(source: Path, destination: Path | None = None) -> Path:
    source = Path(source).resolve(strict=True)
    destination = (
        Path(destination).resolve()
        if destination
        else source.parent / "backups" / f"manual-{stamp()}.sqlite3"
    )
    if source == destination or destination.exists():
        raise ValueError("备份目标已存在，请使用新文件名。")
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Reserve the destination exclusively; never overwrite another backup.
    destination.touch(exist_ok=False)
    try:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original:
            with closing(sqlite3.connect(destination)) as copy:
                original.backup(copy)
        inspect_database(destination)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return destination


def restore_database(source: Path, destination: Path) -> dict:
    source = Path(source).resolve(strict=True)
    destination = Path(destination).resolve()
    if source == destination:
        raise ValueError("备份与恢复目标不能是同一文件。")
    expected = inspect_database(source)
    with database_lock(destination):
        recovery = None
        if destination.exists():
            recovery = destination.parent / "backups" / f"before-restore-{stamp()}.sqlite3"
            recovery.parent.mkdir(parents=True, exist_ok=True)
            # Preserve even a damaged current file before replacement.
            shutil.copy2(destination, recovery)
        temporary = destination.with_name(destination.name + f".restore-{stamp()}")
        try:
            backup_database(source, temporary)
            with closing(sqlite3.connect(temporary)) as database:
                tables = {
                    row[0]
                    for row in database.execute("SELECT name FROM sqlite_master WHERE type='table'")
                }
                if "auth_session" in tables:
                    database.execute("DELETE FROM auth_session")
                    database.commit()
            if inspect_database(temporary) != expected:
                raise ValueError("恢复后的工单数量、负责人或状态核对失败。")
            # Refuse sidecars rather than accidentally pair an old WAL with the restored file.
            if any(
                Path(str(destination) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")
            ):
                raise RuntimeError(
                    "目标存在数据库日志文件，请确认全部服务已停止并完成检查点后恢复。"
                )
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
    return {
        "database": str(destination),
        "recovery_copy": str(recovery) if recovery else None,
        "counts": expected["counts"],
    }
