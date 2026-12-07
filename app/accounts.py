"""Administrator account forms and operational audit pages."""

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from . import reference_repository as repository
from .account_service import ROLE_LABELS, AccountService
from .auth import login_required
from .db import get_db
from .reference_service import ReferenceError

bp = Blueprint("accounts", __name__, url_prefix="/accounts")


@bp.before_request
@login_required
def require_admin():
    if g.user["role"] != "ADMIN":
        abort(403, description="仅管理员可维护账号和查看管理日志。")
    if any(not 0 < value <= 2**63 - 1 for value in (request.view_args or {}).values()):
        abort(404, description="账号不存在。")


def page_number():
    value = request.args.get("page", "1")
    if (
        not value.isascii()
        or not value.isdecimal()
        or len(value) > 7
        or not 1 <= int(value) <= 1_000_000
    ):
        raise ReferenceError("页码无效。")
    return int(value)


@bp.get("")
def index():
    return render_template(
        "accounts/index.html",
        page=AccountService(g.user).list_accounts(page_number()),
        roles=ROLE_LABELS,
    )


@bp.route("/new", methods=["GET", "POST"])
@bp.route("/<int:account_id>/edit", methods=["GET", "POST"])
def edit(account_id=None):
    target = repository.account(get_db(), account_id) if account_id is not None else None
    if account_id is not None and target is None:
        abort(404, description="账号不存在。")
    form = (
        request.form
        if request.method == "POST"
        else dict(target)
        if target
        else {"role": "STUDENT"}
    )
    error, status = None, 200
    if request.method == "POST":
        try:
            room_value = form.get("room_id", "")
            room_id = None
            if room_value:
                if not room_value.isascii() or not room_value.isdecimal() or len(room_value) > 18:
                    raise ReferenceError("宿舍无效。")
                room_id = int(room_value)
            result = AccountService(g.user).save_account(
                account_id,
                form.get("login_name", ""),
                form.get("name", ""),
                form.get("role", ""),
                room_id,
                form.get("password", ""),
            )
            flash(result["message"], "success")
            return redirect(url_for("accounts.index"), code=303)
        except ReferenceError as failure:
            error, status = str(failure), failure.status
    rooms = [
        row
        for row in repository.rooms(get_db())
        if row["enabled"] or (target and row["id"] == target["room_id"])
    ]
    return render_template(
        "accounts/form.html", form=form, target=target, roles=ROLE_LABELS, rooms=rooms, error=error
    ), status


@bp.post("/<int:account_id>/enabled")
def enabled(account_id):
    value = request.form.get("enabled")
    if value not in {"0", "1"}:
        raise ReferenceError("启停状态无效。")
    result = AccountService(g.user).set_enabled(account_id, int(value))
    flash(result["message"], "success")
    return redirect(url_for("accounts.index"), code=303)


@bp.get("/audit")
def audit():
    page, size = page_number(), 20
    rows = (
        get_db()
        .execute(
            """SELECT a.*, u.name AS actor_name FROM audit_log a
                            JOIN app_user u ON u.id = a.actor_id ORDER BY a.id DESC LIMIT ? OFFSET ?""",
            (size, (page - 1) * size),
        )
        .fetchall()
    )
    total = get_db().execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
    return render_template(
        "accounts/audit.html", page={"items": rows, "page": page, "size": size, "total": total}
    )


@bp.errorhandler(ReferenceError)
def account_error(error):
    return render_template("error.html", message=str(error)), error.status
