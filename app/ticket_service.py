"""M3 authorization, state transitions, idempotency and workflow access policy."""

import re
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime

from . import reference_repository as references
from . import ticket_repository as repository
from .db import get_db

STATUS_LABELS = {
    "OPEN": "待接取",
    "IN_PROGRESS": "维修中",
    "PENDING_CONFIRM": "待确认",
    "COMPLETED": "已完成",
    "WITHDRAWN": "已撤回",
    "REJECTED": "已驳回",
}


class TicketError(ValueError):
    def __init__(self, message: str, code: str = "INVALID_INPUT", status: int = 400):
        super().__init__(message)
        self.code, self.status = code, status


def current_account(actor, role: str | None = None):
    account = references.account(get_db(), actor["id"]) if actor is not None else None
    if account is None or not account["enabled"]:
        raise TicketError("请重新登录。", "UNAUTHENTICATED", 401)
    if role and account["role"] != role:
        raise TicketError("当前账号无权执行此操作。", "FORBIDDEN", 403)
    return account


def unavailable():
    raise TicketError("无法访问该工单。", "UNAVAILABLE", 404)


def text(value: str, label: str, minimum: int, maximum: int) -> str:
    value = value.strip()
    if not minimum <= len(value) <= maximum:
        raise TicketError(f"{label}须为 {minimum}～{maximum} 个字符。")
    return value


def integer(value, label: str, minimum: int = 1) -> int:
    if type(value) is not int or not minimum <= value <= 2**63 - 2:
        raise TicketError(f"{label}无效。")
    return value


def timestamp(not_before: str | None = None) -> str:
    time = datetime.now(UTC)
    if not_before:
        time = max(time, datetime.fromisoformat(not_before))
    return time.isoformat(timespec="microseconds")


def brief(row) -> dict:
    return {
        key: row[key]
        for key in ("id", "status", "worker_id", "version", "created_at", "claimed_at")
    }


class TicketService:
    def __init__(self, actor):
        self.actor, self.database = actor, get_db()

    @contextmanager
    def _transaction(self):
        try:
            with self.database:
                self.database.execute("BEGIN IMMEDIATE")
                yield
        except sqlite3.DatabaseError as error:
            raise TicketError("工单暂时无法保存，请稍后重试。", "SAVE_FAILED", 503) from error

    def _result(self, ticket_id: int, message: str) -> dict:
        data = brief(repository.ticket(self.database, ticket_id))
        record = repository.completion(self.database, ticket_id)
        confirmation = repository.confirmation(self.database, ticket_id)
        if record:
            data["history"] = repository.history(self.database, ticket_id)
            data["completion"] = dict(record)
        if confirmation:
            data["confirmation"] = dict(confirmation)
        return {"code": "OK", "message": message, "data": data}

    def create_report(
        self,
        title: str,
        category_id: int,
        description: str,
        phone: str,
        request_key: str,
        photo: bytes | None = None,
    ) -> dict:
        with self._transaction():
            actor = current_account(self.actor, "STUDENT")
            title = text(title, "故障标题", 1, 50)
            description = text(description, "故障描述", 10, 1000)
            phone = phone.strip()
            if not re.fullmatch(r"1[0-9]{10}", phone):
                raise TicketError("联系电话须为以 1 开头的 11 位数字。")
            request_key = text(request_key, "申请标识", 1, 64)
            category_id = integer(category_id, "故障类别")
            existing = repository.by_request_key(self.database, actor["id"], request_key)
            if existing:
                if repository.photo(self.database, existing["id"]) != photo:
                    raise TicketError("同一申请的图片不同，请重新打开申请页面。", "CONFLICT", 409)
                if (
                    existing["title"],
                    existing["category_id"],
                    existing["description"],
                    existing["phone"],
                ) != (title, category_id, description, phone):
                    raise TicketError(
                        "同一申请标识已用于其他内容，请重新打开申请页面。", "CONFLICT", 409
                    )
                return self._result(existing["id"], "该维修申请已提交。")
            room = references.room(self.database, actor["room_id"]) if actor["room_id"] else None
            category = references.category(self.database, category_id)
            if room is None or not room["enabled"]:
                raise TicketError("尚未关联有效宿舍，请联系管理员。")
            if category is None or not category["enabled"]:
                raise TicketError("故障类别不存在或已停用，请重新选择。")
            created = timestamp()
            ticket_id = repository.insert_report(
                self.database,
                {
                    "student_id": actor["id"],
                    "category_id": category_id,
                    "title": title,
                    "description": description,
                    "phone": phone,
                    "request_key": request_key,
                    "room_snapshot": f"{room['building_code']} / {room['room_no']}",
                    "category_snapshot": category["name"],
                    "created_at": created,
                },
            )
            if photo:
                self.database.execute("INSERT INTO ticket_photo VALUES (?,?)", (ticket_id, photo))
            repository.event(self.database, ticket_id, actor["id"], "CREATE", created)
            result = self._result(ticket_id, "维修申请已提交。")
        return result

    def claim_ticket(self, ticket_id: int, version: int) -> dict:
        with self._transaction():
            actor = current_account(self.actor, "WORKER")
            row = repository.ticket(self.database, integer(ticket_id, "工单编号"))
            if row is None:
                unavailable()
            if row["worker_id"] == actor["id"]:
                return self._result(ticket_id, "该工单已由你接取。")
            if row["status"] != "OPEN" or not repository.matching_category(
                self.database, actor["id"], row["category_id"]
            ):
                unavailable()
            time = timestamp(row["created_at"])
            if not repository.claim(
                self.database, ticket_id, integer(version, "工单版本", 0), actor["id"], time
            ):
                raise TicketError("工单状态已变化，请刷新后重试。", "CONFLICT", 409)
            repository.event(self.database, ticket_id, actor["id"], "CLAIM", time)
            result = self._result(ticket_id, "工单已接取。")
        return result

    def submit_completion(self, ticket_id: int, version: int, note: str) -> dict:
        with self._transaction():
            actor = current_account(self.actor, "WORKER")
            row = repository.ticket(self.database, integer(ticket_id, "工单编号"))
            if row is None or row["worker_id"] != actor["id"]:
                unavailable()
            note = text(note, "处理说明", 1, 1000)
            saved = repository.completion(self.database, ticket_id)
            if saved:
                if saved["note"] != note:
                    raise TicketError("完工记录已保存，不能用不同内容覆盖。", "CONFLICT", 409)
                return self._result(ticket_id, "该完工记录已提交。")
            if row["status"] != "IN_PROGRESS" or not repository.complete(
                self.database, ticket_id, integer(version, "工单版本", 0), actor["id"]
            ):
                raise TicketError(
                    "仅维修中的本人工单可提交完工记录，请刷新后重试。", "CONFLICT", 409
                )
            time = self.event_time(ticket_id)
            repository.save_completion(self.database, ticket_id, note, time)
            repository.event(self.database, ticket_id, actor["id"], "COMPLETE", time, note)
            result = self._result(ticket_id, "完工记录已提交，等待学生确认。")
        return result

    def assign(self, ticket_id: int, version: int, worker_id: int, reason: str):
        with self._transaction():
            admin = current_account(self.actor, "ADMIN")
            row = repository.ticket(self.database, integer(ticket_id, "工单编号"))
            if not row:
                unavailable()
            if row["status"] not in ("OPEN", "IN_PROGRESS") or row["version"] != integer(
                version, "工单版本", 0
            ):
                raise TicketError("仅待接取或维修中的工单可派单或改派，请刷新。", "CONFLICT", 409)
            worker = references.account(self.database, integer(worker_id, "维修人员"))
            if (
                not worker
                or worker["role"] != "WORKER"
                or not worker["enabled"]
                or worker_id == row["worker_id"]
                or not repository.matching_category(self.database, worker_id, row["category_id"])
            ):
                raise TicketError("请选择其他启用且服务类别匹配的维修人员。")
            reason = text(reason, "派单原因", 1 if row["worker_id"] else 0, 500)
            time = self.event_time(ticket_id)
            changed = self.database.execute(
                """UPDATE repair_ticket SET worker_id=?,claimed_at=?,status='IN_PROGRESS',
                version=version+1 WHERE id=? AND version=? AND status IN ('OPEN','IN_PROGRESS')""",
                (worker_id, time, ticket_id, version),
            )
            if changed.rowcount != 1:
                raise TicketError("工单已变化，请刷新。", "CONFLICT", 409)
            self.database.execute(
                """INSERT INTO ticket_assignment
                (ticket_id,admin_id,from_id,to_id,reason,assigned_at) VALUES(?,?,?,?,?,?)""",
                (ticket_id, admin["id"], row["worker_id"], worker_id, reason, time),
            )
            return self._result(ticket_id, "已更新工单负责人。")

    def rate(self, ticket_id: int, version: int, stars: int, comment: str):
        with self._transaction():
            student = current_account(self.actor, "STUDENT")
            row = repository.ticket(self.database, integer(ticket_id, "工单编号"))
            if not row or row["student_id"] != student["id"]:
                unavailable()
            if (
                row["status"] != "COMPLETED"
                or row["version"] != integer(version, "工单版本", 0)
                or repository.rating(self.database, ticket_id)
            ):
                raise TicketError("仅本人已完成的工单可评价一次。", "CONFLICT", 409)
            if integer(stars, "评分") > 5:
                raise TicketError("请选 1 至 5 星。")
            when = timestamp(repository.confirmation(self.database, ticket_id)["confirmed_at"])
            self.database.execute(
                "INSERT INTO ticket_rating VALUES (?,?,?,?)",
                (ticket_id, stars, text(comment, "评价", 0, 500), when),
            )
            return self._result(ticket_id, "已提交评价。")

    def event_time(self, ticket_id):
        last = self.database.execute(
            """SELECT MAX(t) FROM (
            SELECT MAX(occurred_at) AS t FROM ticket_event WHERE ticket_id=?
            UNION ALL SELECT MAX(assigned_at) FROM ticket_assignment WHERE ticket_id=?)""",
            (ticket_id, ticket_id),
        ).fetchone()[0]
        return timestamp(last)

    def decide(self, ticket_id: int, version: int, action: str, reason: str):
        rules = {
            "withdraw": ("STUDENT", "OPEN", "WITHDRAWN", "已撤回"),
            "reject": ("ADMIN", "OPEN", "REJECTED", "已驳回"),
            "rework": ("STUDENT", "PENDING_CONFIRM", "IN_PROGRESS", "已交回维修人员返修"),
        }
        role, source, target, message = rules[action]
        with self._transaction():
            actor = current_account(self.actor, role)
            row = repository.ticket(self.database, integer(ticket_id, "工单编号"))
            if not row or (role == "STUDENT" and row["student_id"] != actor["id"]):
                unavailable()
            reason = text(reason, "原因", 0 if action == "withdraw" else 1, 500)
            changed = self.database.execute(
                """UPDATE repair_ticket SET status=?,version=version+1
                WHERE id=? AND status=? AND version=?""",
                (target, ticket_id, source, integer(version, "工单版本", 0)),
            )
            if not changed.rowcount:
                raise TicketError("当前状态不允许此操作，请刷新。", "CONFLICT", 409)
            if action == "rework":
                # The prior note and timestamp remain in the COMPLETE event.
                self.database.execute(
                    "DELETE FROM completion_record WHERE ticket_id=?", (ticket_id,)
                )
            repository.event(
                self.database,
                ticket_id,
                actor["id"],
                action.upper(),
                self.event_time(ticket_id),
                reason,
            )
            return self._result(ticket_id, message)

    def confirm_ticket(self, ticket_id: int, version: int) -> dict:
        with self._transaction():
            actor = current_account(self.actor, "STUDENT")
            row = repository.ticket(self.database, integer(ticket_id, "工单编号"))
            if row is None or row["student_id"] != actor["id"]:
                unavailable()
            if repository.confirmation(self.database, ticket_id):
                return self._result(ticket_id, "该工单已确认完成。")
            record = repository.completion(self.database, ticket_id)
            if (
                record is None
                or row["status"] != "PENDING_CONFIRM"
                or not repository.confirm(
                    self.database, ticket_id, integer(version, "工单版本", 0), actor["id"]
                )
            ):
                raise TicketError(
                    "仅已提交完工记录的待确认工单可确认，请刷新后重试。", "CONFLICT", 409
                )
            time = timestamp(record["submitted_at"])
            repository.save_confirmation(self.database, ticket_id, time)
            repository.event(self.database, ticket_id, actor["id"], "CONFIRM", time)
            result = self._result(ticket_id, "工单已完成。")
        return result


class TicketQueryService:
    """M4 role-scoped lists, filters, details and authorized process history."""

    def __init__(self, actor):
        self.actor, self.database = actor, get_db()

    def report_options(self) -> dict:
        actor = current_account(self.actor, "STUDENT")
        room = references.room(self.database, actor["room_id"]) if actor["room_id"] else None
        return {
            "room": dict(room) if room and room["enabled"] else None,
            "categories": [
                dict(row) for row in references.categories(self.database) if row["enabled"]
            ],
        }

    def list_tickets(
        self,
        scope: str,
        page: int = 1,
        size: int = 20,
        status: str = "",
        ticket_id: int | None = None,
    ) -> dict:
        actor = current_account(self.actor)
        allowed = {"STUDENT": {"mine"}, "WORKER": {"mine", "available"}, "ADMIN": {"all"}}
        if scope not in allowed[actor["role"]]:
            raise TicketError("无权查看该工单范围。", "FORBIDDEN", 403)
        if type(page) is not int or not 1 <= page <= 1_000_000:
            raise TicketError("页码无效。")
        if type(size) is not int or not 1 <= size <= 50:
            raise TicketError("每页条数须为 1～50。")
        if status and status not in STATUS_LABELS:
            raise TicketError("工单状态无效。")
        if ticket_id is not None:
            integer(ticket_id, "工单编号")
        return repository.worklist(self.database, actor, scope, page, size, status, ticket_id)

    def get_ticket(self, ticket_id: int) -> dict:
        actor = current_account(self.actor)
        row = repository.ticket(self.database, integer(ticket_id, "工单编号"))
        if row is None:
            unavailable()
        owned = (
            actor["role"] == "STUDENT"
            and row["student_id"] == actor["id"]
            or actor["role"] == "WORKER"
            and row["worker_id"] == actor["id"]
        )
        available = (
            actor["role"] == "WORKER"
            and row["status"] == "OPEN"
            and repository.matching_category(self.database, actor["id"], row["category_id"])
        )
        if not (owned or available or actor["role"] == "ADMIN"):
            unavailable()
        data = {
            key: row[key]
            for key in (
                "id",
                "title",
                "room_snapshot",
                "category_snapshot",
                "status",
                "version",
                "created_at",
                "claimed_at",
            )
        }
        data["can_claim"] = available
        data["can_complete"] = (
            owned and actor["role"] == "WORKER" and row["status"] == "IN_PROGRESS"
        )
        data["can_confirm"] = (
            owned and actor["role"] == "STUDENT" and row["status"] == "PENDING_CONFIRM"
        )
        if actor["role"] == "ADMIN" and row["status"] in ("OPEN", "IN_PROGRESS"):
            data["worker_id"] = row["worker_id"]
            data["workers"] = repository.candidates(self.database, row)

        data["decision"] = None
        if row["status"] == "OPEN":
            if actor["role"] == "ADMIN":
                data["decision"] = "reject"
            elif owned:
                data["decision"] = "withdraw"
        elif data["can_confirm"]:
            data["decision"] = "rework"
        if owned or actor["role"] == "ADMIN":
            data["assignments"] = repository.assignments(self.database, ticket_id)
            data["rating"] = repository.rating(self.database, ticket_id)
            data["can_rate"] = (
                actor["role"] == "STUDENT" and row["status"] == "COMPLETED" and not data["rating"]
            )
            data["has_photo"] = bool(
                self.database.execute(
                    "SELECT 1 FROM ticket_photo WHERE ticket_id=?", (ticket_id,)
                ).fetchone()
            )
            data.update(
                {
                    "description": row["description"],
                    "phone": row["phone"],
                    "student_name": references.account(self.database, row["student_id"])["name"],
                    "worker_name": references.account(self.database, row["worker_id"])["name"]
                    if row["worker_id"]
                    else None,
                }
            )
            record, confirmation = (
                repository.completion(self.database, ticket_id),
                repository.confirmation(self.database, ticket_id),
            )
            data["history"] = repository.history(self.database, ticket_id)
            data["completion"] = dict(record) if record else None
            data["confirmation"] = dict(confirmation) if confirmation else None
        return data
