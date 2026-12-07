"""M2 reference validation, permissions and atomic maintenance operations."""

from sqlite3 import IntegrityError, Row

from . import reference_repository as repository
from .audit import record
from .db import get_db


class ReferenceError(ValueError):
    """A business failure safe to show to the signed-in user."""

    def __init__(self, message: str, code: str = "INVALID_INPUT", status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


def text_field(value: str, label: str, limit: int) -> str:
    value = value.strip()
    if not 1 <= len(value) <= limit:
        raise ReferenceError(f"{label}须为 1～{limit} 个字符。")
    return value


class ReferenceService:
    """Share reference reads with other modules; restrict all writes to admins."""

    def __init__(self, actor: Row | None):
        self.actor = actor
        self.database = get_db()

    def _authorize(self, admin: bool = False) -> None:
        if self.actor is None:
            raise ReferenceError("请先登录。", "UNAUTHENTICATED", 401)
        # Re-read within each write transaction so a stale caller cannot bypass disablement.
        actor = repository.account(self.database, self.actor["id"])
        if actor is None or not actor["enabled"]:
            raise ReferenceError("账号已停用，请重新登录。", "UNAUTHENTICATED", 401)
        if admin and actor["role"] != "ADMIN":
            raise ReferenceError("仅管理员可维护基础资料。", "FORBIDDEN", 403)

    def list_rooms(self, include_disabled: bool = False) -> list[dict]:
        self._authorize(admin=include_disabled)
        return [
            dict(row)
            for row in repository.rooms(self.database)
            if include_disabled or row["enabled"]
        ]

    def list_categories(self, include_disabled: bool = False) -> list[dict]:
        self._authorize(admin=include_disabled)
        return [
            dict(row)
            for row in repository.categories(self.database)
            if include_disabled or row["enabled"]
        ]

    def get_room(self, room_id: int) -> dict:
        self._authorize()
        room = repository.room(self.database, room_id)
        if room is None or not room["enabled"]:
            raise ReferenceError("宿舍不存在或已停用。", "UNAVAILABLE", 404)
        return dict(room)

    def save_room(self, room_id: int | None, building: str, number: str, enabled: int) -> dict:
        try:
            with self.database:
                self.database.execute("BEGIN IMMEDIATE")
                self._authorize(admin=True)
                building = text_field(building, "楼栋编码", 30)
                number = text_field(number, "房间号", 20)
                self._check_enabled(enabled)
                if room_id is not None and repository.room(self.database, room_id) is None:
                    raise ReferenceError("宿舍不存在。", "NOT_FOUND", 404)
                saved_id = repository.save_room(self.database, room_id, building, number, enabled)
                record(self.database, self.actor["id"], "ROOM_SAVE", "room", saved_id)
            return {
                "code": "OK",
                "message": "宿舍已保存。",
                "data": {"id": saved_id, "enabled": enabled},
            }
        except IntegrityError as error:
            raise ReferenceError("该楼栋下的房间号已存在。", "CONFLICT", 409) from error

    def save_category(self, category_id: int | None, name: str, enabled: int) -> dict:
        try:
            with self.database:
                self.database.execute("BEGIN IMMEDIATE")
                self._authorize(admin=True)
                name = text_field(name, "类别名称", 50)
                self._check_enabled(enabled)
                if (
                    category_id is not None
                    and repository.category(self.database, category_id) is None
                ):
                    raise ReferenceError("故障类别不存在。", "NOT_FOUND", 404)
                saved_id = repository.save_category(self.database, category_id, name, enabled)
                record(self.database, self.actor["id"], "CATEGORY_SAVE", "category", saved_id)
            return {
                "code": "OK",
                "message": "故障类别已保存。",
                "data": {"id": saved_id, "enabled": enabled},
            }
        except IntegrityError as error:
            raise ReferenceError("该故障类别名称已存在。", "CONFLICT", 409) from error

    def set_worker_categories(self, worker_id: int, category_ids: set[int]) -> dict:
        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            self._authorize(admin=True)
            worker = repository.account(self.database, worker_id)
            if worker is None or worker["role"] != "WORKER" or not worker["enabled"]:
                raise ReferenceError("请选择启用中的工人账号。")
            current = repository.worker_categories(self.database, worker_id)
            for category_id in category_ids:
                category = repository.category(self.database, category_id)
                if category is None or (not category["enabled"] and category_id not in current):
                    raise ReferenceError("不能新增不存在或已停用的服务类别。")
            if repository.unfinished_categories(self.database, worker_id) - category_ids:
                raise ReferenceError(
                    "工人仍有维修中或待确认工单，不能移除对应服务类别。", "CONFLICT", 409
                )
            repository.replace_worker_categories(self.database, worker_id, category_ids)
            record(self.database, self.actor["id"], "WORKER_SCOPE", "account", worker_id)
        return {
            "code": "OK",
            "message": "工人服务类别已保存。",
            "data": {"worker_id": worker_id, "category_ids": sorted(category_ids)},
        }

    def assign_student_room(self, student_id: int, room_id: int) -> dict:
        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            self._authorize(admin=True)
            student = repository.account(self.database, student_id)
            if student is None or student["role"] != "STUDENT" or not student["enabled"]:
                raise ReferenceError("请选择启用中的学生账号。")
            room = repository.room(self.database, room_id)
            if room is None or (not room["enabled"] and student["room_id"] != room_id):
                raise ReferenceError("不能关联不存在或已停用的宿舍。")
            repository.assign_room(self.database, student_id, room_id)
            record(self.database, self.actor["id"], "STUDENT_ROOM", "account", student_id)
        return {
            "code": "OK",
            "message": "学生宿舍已保存。",
            "data": {"student_id": student_id, "room_id": room_id},
        }

    @staticmethod
    def _check_enabled(enabled: int) -> None:
        if enabled not in (0, 1):
            raise ReferenceError("请选择有效的启停状态。")
