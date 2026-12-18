"""SQLite connections, schema migration and local demo accounts."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from flask import current_app, g
from werkzeug.security import generate_password_hash

SCHEMA = """
CREATE TABLE IF NOT EXISTS dorm_room (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    building_code TEXT NOT NULL CHECK (length(trim(building_code)) BETWEEN 1 AND 30),
    room_no TEXT NOT NULL CHECK (length(trim(room_no)) BETWEEN 1 AND 20),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    UNIQUE (building_code, room_no)
);
CREATE TABLE IF NOT EXISTS app_user (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    login_name TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('STUDENT', 'WORKER', 'ADMIN')),
    room_id INTEGER REFERENCES dorm_room(id),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1))
);
CREATE TABLE IF NOT EXISTS fault_category (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE CHECK (length(trim(name)) BETWEEN 1 AND 50),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1))
);
CREATE TABLE IF NOT EXISTS worker_category (
    worker_id INTEGER NOT NULL REFERENCES app_user(id),
    category_id INTEGER NOT NULL REFERENCES fault_category(id),
    PRIMARY KEY (worker_id, category_id)
);
CREATE TABLE IF NOT EXISTS repair_ticket (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL REFERENCES app_user(id),
    worker_id INTEGER REFERENCES app_user(id),
    category_id INTEGER NOT NULL REFERENCES fault_category(id),
    title TEXT NOT NULL CHECK (length(trim(title)) BETWEEN 1 AND 50),
    description TEXT NOT NULL CHECK (length(trim(description)) BETWEEN 10 AND 1000),
    phone TEXT NOT NULL CHECK (length(phone) = 11 AND substr(phone, 1, 1) = '1'
                              AND phone NOT GLOB '*[^0-9]*'),
    room_snapshot TEXT NOT NULL CHECK (length(room_snapshot) BETWEEN 1 AND 100),
    category_snapshot TEXT NOT NULL CHECK (length(category_snapshot) BETWEEN 1 AND 50),
    status TEXT NOT NULL CHECK (status IN ('OPEN', 'IN_PROGRESS', 'PENDING_CONFIRM', 'COMPLETED', 'WITHDRAWN', 'REJECTED')),
    version INTEGER NOT NULL DEFAULT 0 CHECK (version >= 0),
    request_key TEXT NOT NULL CHECK (length(request_key) BETWEEN 1 AND 64),
    created_at TEXT NOT NULL,
    claimed_at TEXT,
    UNIQUE (student_id, request_key),
    CHECK ((status IN ('OPEN','WITHDRAWN','REJECTED') AND worker_id IS NULL AND claimed_at IS NULL)
        OR (status NOT IN ('OPEN','WITHDRAWN','REJECTED') AND worker_id IS NOT NULL AND claimed_at IS NOT NULL)),
    CHECK (claimed_at IS NULL OR claimed_at >= created_at)
);
CREATE TABLE IF NOT EXISTS completion_record (
    ticket_id INTEGER PRIMARY KEY REFERENCES repair_ticket(id),
    note TEXT NOT NULL CHECK (length(trim(note)) BETWEEN 1 AND 1000),
    submitted_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS confirmation_record (
    ticket_id INTEGER PRIMARY KEY REFERENCES repair_ticket(id),
    confirmed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ticket_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL REFERENCES repair_ticket(id),
    actor_id INTEGER NOT NULL REFERENCES app_user(id),
    action TEXT NOT NULL CHECK (action IN ('CREATE', 'CLAIM', 'COMPLETE', 'CONFIRM', 'WITHDRAW', 'REWORK', 'REJECT')),
    detail TEXT NOT NULL DEFAULT '',
    occurred_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ticket_assignment (
    id INTEGER PRIMARY KEY,
    ticket_id INTEGER NOT NULL REFERENCES repair_ticket(id),
    admin_id INTEGER NOT NULL REFERENCES app_user(id),
    from_id INTEGER REFERENCES app_user(id),
    to_id INTEGER NOT NULL REFERENCES app_user(id),
    reason TEXT NOT NULL,
    assigned_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assignment ON ticket_assignment(ticket_id,id);
CREATE TABLE IF NOT EXISTS ticket_rating (
    ticket_id INTEGER PRIMARY KEY REFERENCES repair_ticket(id),
    stars INTEGER NOT NULL CHECK(stars BETWEEN 1 AND 5),
    comment TEXT NOT NULL CHECK(length(comment)<=500),
    rated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ticket_photo (
    ticket_id INTEGER PRIMARY KEY REFERENCES repair_ticket(id),
    image BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_session (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES app_user(id),
    expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_session_user ON auth_session(user_id);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_id INTEGER NOT NULL REFERENCES app_user(id),
    action TEXT NOT NULL,
    object_type TEXT NOT NULL,
    object_id INTEGER NOT NULL,
    result TEXT NOT NULL,
    occurred_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ticket_student ON repair_ticket(student_id, created_at);
CREATE INDEX IF NOT EXISTS idx_ticket_worker ON repair_ticket(worker_id, status);
CREATE INDEX IF NOT EXISTS idx_ticket_pool ON repair_ticket(status, category_id, created_at);
CREATE INDEX IF NOT EXISTS idx_ticket_event ON ticket_event(ticket_id, occurred_at, id);
"""


def get_db() -> sqlite3.Connection:
    """Return one request-scoped database connection."""
    if "db" not in g:
        database = Path(current_app.config["DATABASE"])
        database.parent.mkdir(parents=True, exist_ok=True)
        g.db = sqlite3.connect(database)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_error: BaseException | None = None) -> None:
    """Close the request-scoped connection if one was opened."""
    database = g.pop("db", None)
    if database is not None:
        database.close()


def migrate_workflow(database):
    """Rebuild constrained tables together, retaining ids and dependent records."""
    database.execute("PRAGMA foreign_keys = OFF")
    try:
        with database:
            database.execute("BEGIN IMMEDIATE")
            for table in ("repair_ticket", "ticket_event"):
                prefix = f"CREATE TABLE IF NOT EXISTS {table} ("
                definition = SCHEMA.split(prefix, 1)[1].split(";", 1)[0]
                database.execute(f"CREATE TABLE new_{table} (" + definition)
                names = ",".join(
                    row["name"] for row in database.execute(f"PRAGMA table_info({table})")
                )
                database.execute(f"INSERT INTO new_{table} ({names}) SELECT {names} FROM {table}")
                database.execute(f"DROP TABLE {table}")
                database.execute(f"ALTER TABLE new_{table} RENAME TO {table}")
            database.execute("""UPDATE ticket_event SET detail=COALESCE(
                (SELECT note FROM completion_record WHERE ticket_id=ticket_event.ticket_id),'')
                WHERE action='COMPLETE'""")
            if database.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("工单升级外键检查失败，已回滚。")
    finally:
        database.execute("PRAGMA foreign_keys = ON")


def init_db() -> None:
    """Apply additive module schemas and back up existing databases before upgrading."""
    database = get_db()
    columns = {row["name"] for row in database.execute("PRAGMA table_info(app_user)")}
    has_tickets = database.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'repair_ticket'"
    ).fetchone()
    has_sessions = database.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'auth_session'"
    ).fetchone()
    legacy_workflow = has_tickets and not any(
        row["name"] == "detail" for row in database.execute("PRAGMA table_info(ticket_event)")
    )
    upgrade = (
        "m2"
        if columns and "room_id" not in columns
        else "m3"
        if columns and not has_tickets
        else "accounts"
        if columns and not has_sessions
        else "workflow"
        if legacy_workflow
        else None
    )
    if upgrade:
        backup_dir = Path(current_app.config["DATABASE"]).parent / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        with closing(sqlite3.connect(backup_dir / f"before-{upgrade}-{stamp}.sqlite3")) as backup:
            database.backup(backup)
    if legacy_workflow:
        migrate_workflow(database)
    database.executescript(SCHEMA)
    if columns and "room_id" not in columns:
        database.execute("ALTER TABLE app_user ADD COLUMN room_id INTEGER REFERENCES dorm_room(id)")
    database.execute("CREATE INDEX IF NOT EXISTS idx_user_room ON app_user(room_id)")
    count = database.execute("SELECT COUNT(*) FROM app_user").fetchone()[0]
    if count == 0:
        demo_users = [
            ("student001", "Student@123", "张同学", "STUDENT"),
            ("worker001", "Worker@123", "李师傅", "WORKER"),
            ("admin001", "Admin@123", "系统管理员", "ADMIN"),
        ]
        database.executemany(
            """
            INSERT INTO app_user (login_name, password_hash, name, role)
            VALUES (?, ?, ?, ?)
            """,
            [
                (login_name, generate_password_hash(password), name, role)
                for login_name, password, name, role in demo_users
            ],
        )
    database.commit()
