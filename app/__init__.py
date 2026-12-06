"""Application factory for the dormitory repair management system."""

from __future__ import annotations

import os
from pathlib import Path

from flask import Flask

from . import auth
from .db import close_db, init_db


def create_app(test_config: dict | None = None) -> Flask:
    """Create and configure a Flask application instance."""
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", "development-only-change-me"),
        DATABASE=Path(app.instance_path) / "dormitory.sqlite3",
    )
    if test_config:
        app.config.update(test_config)

    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    app.teardown_appcontext(close_db)
    app.register_blueprint(auth.bp)

    with app.app_context():
        init_db()

    return app
