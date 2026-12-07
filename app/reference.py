"""Administrator HTML pages for M2 reference maintenance."""

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from . import reference_repository as repository
from .auth import login_required
from .db import get_db
from .reference_service import ReferenceError, ReferenceService

bp = Blueprint("reference", __name__, url_prefix="/reference")


@bp.before_request
@login_required
def require_admin():
    if g.user["role"] != "ADMIN":
        abort(403, description="仅管理员可维护基础资料。")
    if any(not 0 < value <= 2**63 - 1 for value in (request.view_args or {}).values()):
        abort(404, description="资料不存在。")


def enabled_field() -> int:
    value = request.form.get("enabled")
    if value not in {"0", "1"}:
        raise ReferenceError("请选择有效的启停状态。")
    return int(value)


@bp.get("/rooms")
def rooms():
    return render_template(
        "reference/rooms.html", rooms=ReferenceService(g.user).list_rooms(include_disabled=True)
    )


@bp.route("/rooms/new", methods=["GET", "POST"])
@bp.route("/rooms/<int:room_id>/edit", methods=["GET", "POST"])
def room_form(room_id: int | None = None):
    room = repository.room(get_db(), room_id) if room_id is not None else None
    if room_id is not None and room is None:
        abort(404, description="宿舍不存在。")
    form = request.form if request.method == "POST" else dict(room) if room else {"enabled": 1}
    error, status = None, 200
    if request.method == "POST":
        try:
            result = ReferenceService(g.user).save_room(
                room_id, form.get("building_code", ""), form.get("room_no", ""), enabled_field()
            )
            flash(result["message"], "success")
            return redirect(url_for("reference.rooms"), code=303)
        except ReferenceError as failure:
            error, status = str(failure), failure.status
    return render_template(
        "reference/room_form.html", form=form, error=error, editing=room is not None
    ), status


@bp.get("/categories")
def categories():
    return render_template(
        "reference/categories.html",
        categories=ReferenceService(g.user).list_categories(include_disabled=True),
    )


@bp.route("/categories/new", methods=["GET", "POST"])
@bp.route("/categories/<int:category_id>/edit", methods=["GET", "POST"])
def category_form(category_id: int | None = None):
    category = repository.category(get_db(), category_id) if category_id is not None else None
    if category_id is not None and category is None:
        abort(404, description="故障类别不存在。")
    form = (
        request.form if request.method == "POST" else dict(category) if category else {"enabled": 1}
    )
    error, status = None, 200
    if request.method == "POST":
        try:
            result = ReferenceService(g.user).save_category(
                category_id, form.get("name", ""), enabled_field()
            )
            flash(result["message"], "success")
            return redirect(url_for("reference.categories"), code=303)
        except ReferenceError as failure:
            error, status = str(failure), failure.status
    return render_template(
        "reference/category_form.html", form=form, error=error, editing=category is not None
    ), status


@bp.get("/workers")
def workers():
    database = get_db()
    workers = repository.accounts_by_role(database, "WORKER")
    names = {category["id"]: category["name"] for category in repository.categories(database)}
    scopes = {
        worker["id"]: [
            names[key] for key in sorted(repository.worker_categories(database, worker["id"]))
        ]
        for worker in workers
    }
    return render_template("reference/workers.html", workers=workers, scopes=scopes)


@bp.route("/workers/<int:worker_id>/edit", methods=["GET", "POST"])
def worker_form(worker_id: int):
    database = get_db()
    worker = repository.account(database, worker_id)
    if worker is None or worker["role"] != "WORKER":
        abort(404, description="工人账号不存在。")
    current = repository.worker_categories(database, worker_id)
    selected = {str(key) for key in current}
    error, status = None, 200
    if request.method == "POST":
        selected = set(request.form.getlist("category_ids"))
        try:
            if any(
                not value.isascii() or not value.isdecimal() or len(value) > 18
                for value in selected
            ):
                raise ReferenceError("请选择有效的故障类别。")
            result = ReferenceService(g.user).set_worker_categories(
                worker_id, {int(value) for value in selected}
            )
            flash(result["message"], "success")
            return redirect(url_for("reference.workers"), code=303)
        except ReferenceError as failure:
            error, status = str(failure), failure.status
    categories = [
        row for row in repository.categories(database) if row["enabled"] or row["id"] in current
    ]
    return render_template(
        "reference/worker_form.html",
        worker=worker,
        categories=categories,
        selected=selected,
        error=error,
    ), status


@bp.get("/students")
def students():
    return render_template(
        "reference/students.html", students=repository.accounts_by_role(get_db(), "STUDENT")
    )


@bp.route("/students/<int:student_id>/edit", methods=["GET", "POST"])
def student_form(student_id: int):
    database = get_db()
    student = repository.account(database, student_id)
    if student is None or student["role"] != "STUDENT":
        abort(404, description="学生账号不存在。")
    selected = str(student["room_id"] or "")
    error, status = None, 200
    if request.method == "POST":
        selected = request.form.get("room_id", "")
        try:
            if not selected.isascii() or not selected.isdecimal() or len(selected) > 18:
                raise ReferenceError("请选择有效的宿舍。")
            result = ReferenceService(g.user).assign_student_room(student_id, int(selected))
            flash(result["message"], "success")
            return redirect(url_for("reference.students"), code=303)
        except ReferenceError as failure:
            error, status = str(failure), failure.status
    rooms = [
        row
        for row in repository.rooms(database)
        if row["enabled"] or row["id"] == student["room_id"]
    ]
    return render_template(
        "reference/student_form.html", student=student, rooms=rooms, selected=selected, error=error
    ), status
