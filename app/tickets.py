"""HTML entry points for the M3 workflow actions."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for

from . import photos, ticket_repository
from .auth import login_required
from .db import get_db
from .ticket_service import STATUS_LABELS, TicketError, TicketQueryService, TicketService

bp = Blueprint("tickets", __name__, url_prefix="/tickets")


@bp.before_request
@login_required
def require_login():
    if any(not 0 < value <= 2**63 - 2 for value in (request.view_args or {}).values()):
        abort(404, description="无法访问该工单。")


@bp.app_template_filter("beijing_time")
def beijing_time(value: str | None) -> str:
    if not value:
        return "—"
    return (
        datetime.fromisoformat(value)
        .astimezone(timezone(timedelta(hours=8)))
        .strftime("%Y-%m-%d %H:%M:%S")
    )


@bp.app_context_processor
def ticket_template_helpers():
    return {
        "status_labels": STATUS_LABELS,
        "action_labels": {
            "CREATE": "提交维修申请",
            "CLAIM": "接取工单",
            "COMPLETE": "提交完工记录",
            "CONFIRM": "确认工单完成",
            "WITHDRAW": "撤回工单",
            "REJECT": "驳回申请",
            "REWORK": "申请返修",
        },
        "role_labels": {"STUDENT": "学生", "WORKER": "工人", "ADMIN": "管理员"},
    }


def form_integer(name: str, minimum: int = 1) -> int:
    value = request.form.get(name, "")
    if not value.isascii() or not value.isdecimal() or len(value) > 18 or int(value) < minimum:
        if name in ("worker_id", "stars"):
            raise TicketError("请选择维修人员。" if name == "worker_id" else "请选择评分。")
        raise TicketError(
            "工单版本无效，请刷新页面。" if name == "version" else "请选择有效的故障类别。"
        )
    return int(value)


@bp.get("")
def index():
    default_scope = {"STUDENT": "mine", "WORKER": "available", "ADMIN": "all"}[g.user["role"]]
    scope = request.args.get("scope", default_scope)
    value = request.args.get("page", "1")
    if not value.isascii() or not value.isdecimal() or len(value) > 7:
        raise TicketError("页码无效。")
    size_value = request.args.get("size", "20")
    ticket_value = request.args.get("ticket_id", "").strip()
    if not size_value.isascii() or not size_value.isdecimal() or len(size_value) > 2:
        raise TicketError("每页条数须为 1～50。")
    if ticket_value and (
        not ticket_value.isascii()
        or not ticket_value.isdecimal()
        or len(ticket_value) > 18
        or int(ticket_value) < 1
    ):
        raise TicketError("工单编号无效。")
    status = request.args.get("status", "")
    page = TicketQueryService(g.user).list_tickets(
        scope, int(value), int(size_value), status, int(ticket_value) if ticket_value else None
    )
    return render_template(
        "tickets/index.html", page=page, scope=scope, status=status, ticket_value=ticket_value
    )


@bp.route("/new", methods=["GET", "POST"])
def create():
    options = TicketQueryService(g.user).report_options()
    form = request.form if request.method == "POST" else {"request_key": uuid4().hex}
    error, status = None, 200
    if request.method == "POST":
        try:
            result = TicketService(g.user).create_report(
                form.get("title", ""),
                form_integer("category_id"),
                form.get("description", ""),
                form.get("phone", ""),
                form.get("request_key", ""),
                photos.normalize(request.files.get("photo")),
            )
            flash(result["message"], "success")
            return redirect(url_for("tickets.detail", ticket_id=result["data"]["id"]), code=303)
        except TicketError as failure:
            error, status = str(failure), failure.status
    return render_template("tickets/create.html", form=form, options=options, error=error), status


@bp.get("/<int:ticket_id>")
def detail(ticket_id: int):
    return render_template(
        "tickets/detail.html", ticket=TicketQueryService(g.user).get_ticket(ticket_id)
    )


def run_action(ticket_id: int, action: str):
    try:
        service, version = TicketService(g.user), form_integer("version", 0)
        if action == "assign":
            result = service.assign(
                ticket_id,
                version,
                form_integer("worker_id"),
                request.form.get("assignment_reason", ""),
            )
        elif action == "rate":
            result = service.rate(
                ticket_id, version, form_integer("stars"), request.form.get("comment", "")
            )

        elif action in ("withdraw", "reject", "rework"):
            result = service.decide(ticket_id, version, action, request.form.get("reason", ""))
        elif action == "claim":
            result = service.claim_ticket(ticket_id, version)
        elif action == "complete":
            result = service.submit_completion(ticket_id, version, request.form.get("note", ""))
        else:
            result = service.confirm_ticket(ticket_id, version)
        flash(result["message"], "success")
        return redirect(url_for("tickets.detail", ticket_id=ticket_id), code=303)
    except TicketError as failure:
        ticket = TicketQueryService(g.user).get_ticket(ticket_id)
        return render_template(
            "tickets/detail.html",
            ticket=ticket,
            error=str(failure),
            note=request.form.get("note", ""),
        ), failure.status


@bp.post("/<int:ticket_id>/claim")
def claim(ticket_id: int):
    return run_action(ticket_id, "claim")


@bp.post("/<int:ticket_id>/completion")
def complete(ticket_id: int):
    return run_action(ticket_id, "complete")


@bp.post("/<int:ticket_id>/confirm")
def confirm(ticket_id: int):
    return run_action(ticket_id, "confirm")


@bp.post("/<int:ticket_id>/assign")
def assign(ticket_id):
    return run_action(ticket_id, "assign")


@bp.post("/<int:ticket_id>/rate")
def rate(ticket_id):
    return run_action(ticket_id, "rate")


@bp.get("/<int:ticket_id>/photo")
def photo(ticket_id):
    ticket = TicketQueryService(g.user).get_ticket(ticket_id)
    if not ticket.get("has_photo"):
        abort(404, description="无法访问该工单。")
    return Response(ticket_repository.photo(get_db(), ticket_id), mimetype="image/jpeg")


@bp.post("/<int:ticket_id>/withdraw")
def withdraw(ticket_id):
    return run_action(ticket_id, "withdraw")


@bp.post("/<int:ticket_id>/reject")
def reject(ticket_id):
    return run_action(ticket_id, "reject")


@bp.post("/<int:ticket_id>/rework")
def rework(ticket_id):
    return run_action(ticket_id, "rework")


@bp.errorhandler(TicketError)
def workflow_error(error):
    return render_template("error.html", message=str(error)), error.status
