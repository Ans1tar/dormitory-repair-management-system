"""Authentication and role-aware landing page for module M1."""

from __future__ import annotations

from functools import wraps
from typing import Callable, TypeVar

from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

from .db import get_db

bp = Blueprint("auth", __name__)
View = TypeVar("View", bound=Callable[..., object])


@bp.before_app_request
def load_logged_in_user() -> None:
    """Load the current user from the signed session cookie."""
    user_id = session.get("user_id")
    g.user = None
    if user_id is not None:
        g.user = (
            get_db()
            .execute(
                "SELECT id, login_name, name, role, enabled FROM app_user WHERE id = ?",
                (user_id,),
            )
            .fetchone()
        )
        if g.user is None or not g.user["enabled"]:
            session.clear()
            g.user = None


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
        if user is None or not check_password_hash(user["password_hash"], password):
            error = "账号或密码不正确。"
        elif not user["enabled"]:
            error = "该账号已停用，请联系管理员。"
        if error is None:
            session.clear()
            session["user_id"] = user["id"]
            return redirect(url_for("auth.dashboard"))
        flash(error, "error")
    return render_template("auth/login.html")


@bp.post("/logout")
@login_required
def logout():
    session.clear()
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
