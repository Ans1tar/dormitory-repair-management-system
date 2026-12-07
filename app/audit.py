"""Append-only operational audit without credentials or personal form contents."""

from datetime import UTC, datetime


def record(database, actor_id: int, action: str, object_type: str, object_id: int, result="OK"):
    database.execute(
        """INSERT INTO audit_log (actor_id, action, object_type, object_id, result, occurred_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (
            actor_id,
            action,
            object_type,
            object_id,
            result,
            datetime.now(UTC).isoformat(timespec="microseconds"),
        ),
    )


LABELS = {
    "ACCOUNT_CREATE": "新增账号",
    "ACCOUNT_UPDATE": "编辑账号",
    "ACCOUNT_ENABLE": "启用账号",
    "ACCOUNT_DISABLE": "停用账号",
    "ROOM_SAVE": "保存宿舍",
    "CATEGORY_SAVE": "保存故障类别",
    "WORKER_SCOPE": "调整服务类别",
    "STUDENT_ROOM": "关联学生宿舍",
    "accounts.edit": "维护账号",
    "accounts.enabled": "账号启停",
    "reference.room_form": "维护宿舍",
    "reference.category_form": "维护类别",
    "reference.worker_form": "维护服务类别",
    "reference.student_form": "维护学生宿舍",
    "tickets.create": "提交维修申请",
    "tickets.claim": "接取工单",
    "tickets.complete": "提交完工记录",
    "tickets.confirm": "确认工单完成",
}
