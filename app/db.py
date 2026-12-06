"""SQLite connection and schema bootstrap for module M1."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from flask import current_app, g
from werkzeug.security import generate_password_hash


SCHEMA = """
CREATE TABLE IF NOT EXISTS app_user (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    login_name TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('STUDENT', 'WORKER', 'ADMIN')),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1))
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
    """Create module M1 tables and non-production demo accounts."""
    database = get_db()
    database.executescript(SCHEMA)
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
