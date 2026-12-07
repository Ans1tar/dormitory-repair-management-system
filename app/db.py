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


def init_db() -> None:
    """Apply additive M1/M2 schema changes without replacing existing accounts."""
    database = get_db()
    columns = {row["name"] for row in database.execute("PRAGMA table_info(app_user)")}
    if columns and "room_id" not in columns:
        backup_dir = Path(current_app.config["DATABASE"]).parent / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        with closing(sqlite3.connect(backup_dir / f"before-m2-{stamp}.sqlite3")) as backup:
            database.backup(backup)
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
