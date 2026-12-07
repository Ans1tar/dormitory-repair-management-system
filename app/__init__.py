"""Application factory for the dormitory repair management system."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from flask import Flask, g, render_template
from werkzeug.exceptions import HTTPException

from . import auth, reference, tickets
from .db import close_db, init_db
from .security import csrf_token, protect_forms


def create_app(test_config: dict | None = None) -> Flask:
    """Create and configure a Flask application instance."""
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", "development-only-change-me"),
        DATABASE=Path(app.instance_path) / "dormitory.sqlite3",
        SESSION_COOKIE_SAMESITE="Lax",
    )
    if test_config:
        app.config.update(test_config)

    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    app.teardown_appcontext(close_db)
    app.register_blueprint(auth.bp)
    app.register_blueprint(reference.bp)
    app.register_blueprint(tickets.bp)
    app.before_request(protect_forms)

    @app.context_processor
    def template_helpers():
        role_labels = {"STUDENT": "学生", "WORKER": "工人", "ADMIN": "管理员"}
        return {
            "csrf_token": csrf_token,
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
