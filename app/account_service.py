"""M1 administrator account maintenance with immutable roles and revocable access."""

from sqlite3 import IntegrityError

from werkzeug.security import generate_password_hash

from . import reference_repository as repository
from .audit import record
from .reference_service import ReferenceError, ReferenceService, text_field

ROLE_LABELS = {"STUDENT": "学生", "WORKER": "工人", "ADMIN": "管理员"}


class AccountService(ReferenceService):
    def list_accounts(self, page: int = 1, size: int = 20) -> dict:
        self._authorize(admin=True)
        if type(page) is not int or page < 1 or page > 1_000_000:
            raise ReferenceError("页码无效。")
        rows = self.database.execute(
            """SELECT u.id, u.login_name, u.name, u.role, u.enabled, u.room_id, r.building_code, r.room_no
               FROM app_user u LEFT JOIN dorm_room r ON r.id = u.room_id ORDER BY u.id LIMIT ? OFFSET ?""",
            (size, (page - 1) * size),
        ).fetchall()
        return {
            "items": rows,
            "total": self.database.execute("SELECT COUNT(*) FROM app_user").fetchone()[0],
            "page": page,
            "size": size,
        }

    def save_account(
        self,
        account_id: int | None,
        login_name: str,
        name: str,
        role: str,
        room_id: int | None,
        password: str = "",
    ) -> dict:
        login_name, name = text_field(login_name, "账号", 50), text_field(name, "姓名", 50)
        if role not in ROLE_LABELS:
            raise ReferenceError("请选择有效身份。")
        if account_id is None and not 1 <= len(password) <= 128:
            raise ReferenceError("初始密码须为 1～128 个字符。")
        password_hash = generate_password_hash(password) if account_id is None else None
        try:
            with self.database:
                self.database.execute("BEGIN IMMEDIATE")
                self._authorize(admin=True)
                existing = (
                    repository.account(self.database, account_id)
                    if account_id is not None
                    else None
                )
                if account_id is not None and existing is None:
                    raise ReferenceError("账号不存在。", "NOT_FOUND", 404)
                if existing and existing["role"] != role:
                    raise ReferenceError("已创建账号的身份不可修改。")
                if role == "STUDENT":
                    if type(room_id) is not int or not 1 <= room_id <= 2**63 - 1:
                        raise ReferenceError("学生必须关联有效宿舍。")
                    room = repository.room(self.database, room_id)
                    if room is None or (
                        not room["enabled"] and (existing is None or existing["room_id"] != room_id)
                    ):
                        raise ReferenceError("不能关联不存在或已停用的宿舍。")
                elif room_id is not None:
                    raise ReferenceError("工人和管理员无需关联学生宿舍。")
                if account_id is None:
                    cursor = self.database.execute(
                        "INSERT INTO app_user (login_name, password_hash, name, role, room_id) VALUES (?, ?, ?, ?, ?)",
                        (login_name, password_hash, name, role, room_id),
                    )
                    account_id = cursor.lastrowid
                    action = "ACCOUNT_CREATE"
                else:
                    self.database.execute(
                        "UPDATE app_user SET login_name = ?, name = ?, room_id = ? WHERE id = ?",
                        (login_name, name, room_id, account_id),
                    )
                    action = "ACCOUNT_UPDATE"
                record(self.database, self.actor["id"], action, "account", account_id)
            return {"code": "OK", "message": "账号已保存。", "data": {"id": account_id}}
        except IntegrityError as failure:
            raise ReferenceError("该账号已存在。", "CONFLICT", 409) from failure

    def set_enabled(self, account_id: int, enabled: int) -> dict:
        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            self._authorize(admin=True)
            self._check_enabled(enabled)
            target = repository.account(self.database, account_id)
            if target is None:
                raise ReferenceError("账号不存在。", "NOT_FOUND", 404)
            if not enabled:
                if target["role"] == "ADMIN" and target["enabled"]:
                    count = self.database.execute(
                        "SELECT COUNT(*) FROM app_user WHERE role = 'ADMIN' AND enabled = 1"
                    ).fetchone()[0]
                    if count <= 1:
                        raise ReferenceError("必须保留至少一个启用的管理员。", "CONFLICT", 409)
                if target["role"] == "WORKER" and repository.unfinished_categories(
                    self.database, account_id
                ):
                    raise ReferenceError("工人仍有维修中或待确认工单，不能停用。", "CONFLICT", 409)
                self.database.execute("DELETE FROM auth_session WHERE user_id = ?", (account_id,))
            self.database.execute(
                "UPDATE app_user SET enabled = ? WHERE id = ?", (enabled, account_id)
            )
            record(
                self.database,
                self.actor["id"],
                "ACCOUNT_ENABLE" if enabled else "ACCOUNT_DISABLE",
                "account",
                account_id,
            )
        return {
            "code": "OK",
            "message": "账号已启用。" if enabled else "账号已停用。",
            "data": {"id": account_id, "enabled": enabled},
        }
