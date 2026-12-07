"""Authentication and role-aware landing page for module M1."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from functools import wraps
from hashlib import sha256
from typing import Callable, TypeVar

from flask import (
    Blueprint,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash

from .db import get_db

bp = Blueprint("auth", __name__)
View = TypeVar("View", bound=Callable[..., object])


@bp.before_app_request
def load_logged_in_user() -> None:
    """Load the current user from the signed session cookie."""
    token = session.get("auth_token")
    g.user = None
    if token:
        g.user = (
            get_db()
            .execute(
                """SELECT u.id, u.login_name, u.name, u.role, u.enabled FROM app_user u
               JOIN auth_session s ON s.user_id = u.id
               WHERE s.token_hash = ? AND s.expires_at > ?""",
                (sha256(token.encode()).hexdigest(), datetime.now(UTC).isoformat()),
            )
            .fetchone()
        )
        if g.user is None or not g.user["enabled"]:
            session.clear()
            g.user = None


def revoke_session():
    token = session.get("auth_token")
    if token:
        get_db().execute(
            "DELETE FROM auth_session WHERE token_hash = ?", (sha256(token.encode()).hexdigest(),)
        )
        get_db().commit()
    session.clear()


def login_required(view: View) -> View:
    """Require an authenticated account before entering a view."""

    @wraps(view)
    def wrapped_view(*args: object, **kwargs: object):
        if g.user is None:
            flash("请先登录后再继续。", "warning")
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)

    return wrapped_view  # type: ignore[return-value]


@bp.route("/")
def index():
    if g.user is None:
        return redirect(url_for("auth.login"))
    return redirect(url_for("auth.dashboard"))


@bp.route("/login", methods=("GET", "POST"))
def login():
    if request.method == "POST":
        login_name = request.form.get("login_name", "").strip()
        password = request.form.get("password", "")
        user = (
            get_db()
            .execute("SELECT * FROM app_user WHERE login_name = ?", (login_name,))
            .fetchone()
        )
        error = None
        if (
            len(password) > 128
            or user is None
            or not check_password_hash(user["password_hash"], password)
        ):
            error = "账号或密码不正确。"
        elif not user["enabled"]:
            error = "该账号已停用，请联系管理员。"
        if error is None:
            revoke_session()
            token = secrets.token_urlsafe(32)
            expires = datetime.now(UTC) + timedelta(hours=current_app.config["SESSION_HOURS"])
            database = get_db()
            database.execute(
                "DELETE FROM auth_session WHERE expires_at <= ?", (datetime.now(UTC).isoformat(),)
            )
            database.execute(
                "INSERT INTO auth_session VALUES (?, ?, ?)",
                (sha256(token.encode()).hexdigest(), user["id"], expires.isoformat()),
            )
            database.commit()
            session["auth_token"] = token
            return redirect(url_for("auth.dashboard"))
        flash(error, "error")
    return render_template("auth/login.html")


@bp.post("/logout")
@login_required
def logout():
    revoke_session()
    flash("你已安全退出。", "success")
    return redirect(url_for("auth.login"))


@bp.route("/dashboard")
@login_required
def dashboard():
    role_labels = {"STUDENT": "学生", "WORKER": "工人", "ADMIN": "管理员"}
    return render_template(
        "dashboard.html",
        role_label=role_labels[g.user["role"]],
    )
