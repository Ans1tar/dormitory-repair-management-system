"""Application factory for the dormitory repair management system."""

from __future__ import annotations

import os
import secrets
import sqlite3
from pathlib import Path

from flask import Flask, g, render_template, request
from werkzeug.exceptions import HTTPException

from . import accounts, auth, reference, tickets
from .audit import LABELS, record
from .db import close_db, get_db, init_db
from .security import csrf_token, protect_forms


def create_app(test_config: dict | None = None) -> Flask:
    """Create and configure a Flask application instance."""
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY"),
        SESSION_HOURS=8,
        SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "").lower() in {"1", "true", "yes"},
        MAX_CONTENT_LENGTH=64 * 1024,
        DATABASE=Path(app.instance_path) / "dormitory.sqlite3",
        SESSION_COOKIE_SAMESITE="Lax",
    )
    if test_config:
        app.config.update(test_config)

    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    if not app.config["SECRET_KEY"]:
        key_file = Path(app.instance_path) / "secret_key"
        try:
            with key_file.open("x", encoding="utf-8") as file:
                file.write(secrets.token_hex(32))
        except FileExistsError:
            pass
        app.config["SECRET_KEY"] = key_file.read_text(encoding="utf-8").strip()
    app.teardown_appcontext(close_db)
    app.register_blueprint(auth.bp)
    app.register_blueprint(accounts.bp)
    app.register_blueprint(reference.bp)
    app.register_blueprint(tickets.bp)

    @app.before_request
    def photo_limit():
        if request.endpoint == "tickets.create" and request.method == "POST":
            request.max_content_length = 2 * 1024 * 1024 + 65536

    app.before_request(protect_forms)

    @app.after_request
    def response_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'self'"
        )
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        if (
            request.method == "POST"
            and response.status_code >= 400
            and g.user
            and request.endpoint in LABELS
        ):
            try:
                database = get_db()
                database.rollback()
                object_id = next(iter((request.view_args or {}).values()), 0)
                record(
                    database,
                    g.user["id"],
                    request.endpoint,
                    "request",
                    object_id,
                    f"HTTP_{response.status_code}",
                )
                database.commit()
            except sqlite3.DatabaseError:
                app.logger.error("Unable to write rejected-operation audit")
        return response

    @app.context_processor
    def template_helpers():
        role_labels = {"STUDENT": "学生", "WORKER": "工人", "ADMIN": "管理员"}
        return {
            "csrf_token": csrf_token,
            "audit_labels": LABELS,
            "role_label": role_labels.get(g.user["role"], "") if g.user else "",
        }

    @app.errorhandler(HTTPException)
    def http_error(error):
        return render_template("error.html", message=error.description), error.code

    @app.errorhandler(sqlite3.OperationalError)
    def database_error(error):
        app.logger.error("Database operation failed: %s", error)
        return render_template("error.html", message="数据暂时无法保存，请稍后重试。"), 503

    with app.app_context():
        init_db()

    return app
