"""SQL boundary for reference data and maintenance eligibility reads."""

from sqlite3 import Connection, Row


def rooms(database: Connection) -> list[Row]:
    return database.execute(
        "SELECT * FROM dorm_room ORDER BY building_code, room_no, id"
    ).fetchall()


def categories(database: Connection) -> list[Row]:
    return database.execute("SELECT * FROM fault_category ORDER BY name, id").fetchall()


def room(database: Connection, room_id: int) -> Row | None:
    return database.execute("SELECT * FROM dorm_room WHERE id = ?", (room_id,)).fetchone()


def category(database: Connection, category_id: int) -> Row | None:
    return database.execute("SELECT * FROM fault_category WHERE id = ?", (category_id,)).fetchone()


def account(database: Connection, account_id: int) -> Row | None:
    return database.execute("SELECT * FROM app_user WHERE id = ?", (account_id,)).fetchone()


def accounts_by_role(database: Connection, role: str) -> list[Row]:
    return database.execute(
        """SELECT u.id, u.login_name, u.name, u.enabled, u.room_id,
                  r.building_code, r.room_no, r.enabled AS room_enabled
           FROM app_user u LEFT JOIN dorm_room r ON r.id = u.room_id
           WHERE u.role = ? ORDER BY u.login_name, u.id""",
        (role,),
    ).fetchall()


def save_room(
    database: Connection, room_id: int | None, building: str, number: str, enabled: int
) -> int:
    if room_id is None:
        cursor = database.execute(
            "INSERT INTO dorm_room (building_code, room_no, enabled) VALUES (?, ?, ?)",
            (building, number, enabled),
        )
        return cursor.lastrowid
    database.execute(
        "UPDATE dorm_room SET building_code = ?, room_no = ?, enabled = ? WHERE id = ?",
        (building, number, enabled, room_id),
    )
    return room_id


def save_category(database: Connection, category_id: int | None, name: str, enabled: int) -> int:
    if category_id is None:
        cursor = database.execute(
            "INSERT INTO fault_category (name, enabled) VALUES (?, ?)", (name, enabled)
        )
        return cursor.lastrowid
    database.execute(
        "UPDATE fault_category SET name = ?, enabled = ? WHERE id = ?",
        (name, enabled, category_id),
    )
    return category_id


def worker_categories(database: Connection, worker_id: int) -> set[int]:
    return {
        row[0]
        for row in database.execute(
            "SELECT category_id FROM worker_category WHERE worker_id = ?", (worker_id,)
        )
    }


def replace_worker_categories(database: Connection, worker_id: int, category_ids: set[int]) -> None:
    database.execute("DELETE FROM worker_category WHERE worker_id = ?", (worker_id,))
    database.executemany(
        "INSERT INTO worker_category (worker_id, category_id) VALUES (?, ?)",
        [(worker_id, category_id) for category_id in sorted(category_ids)],
    )


def unfinished_categories(database: Connection, worker_id: int) -> set[int]:
    # M2 runs before M3 is installed; an absent ticket table means no tickets exist.
    exists = database.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'repair_ticket'"
    ).fetchone()
    if not exists:
        return set()
    return {
        row[0]
        for row in database.execute(
            """SELECT DISTINCT category_id FROM repair_ticket
               WHERE worker_id = ? AND status IN ('IN_PROGRESS', 'PENDING_CONFIRM')""",
            (worker_id,),
        )
    }


def assign_room(database: Connection, student_id: int, room_id: int) -> None:
    database.execute("UPDATE app_user SET room_id = ? WHERE id = ?", (room_id, student_id))
