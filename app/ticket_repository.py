"""SQL boundary for atomic ticket transitions and limited workflow reads."""

from sqlite3 import Connection, Row


def ticket(database: Connection, ticket_id: int) -> Row | None:
    return database.execute("SELECT * FROM repair_ticket WHERE id = ?", (ticket_id,)).fetchone()


def by_request_key(database: Connection, student_id: int, key: str) -> Row | None:
    return database.execute(
        "SELECT * FROM repair_ticket WHERE student_id = ? AND request_key = ?", (student_id, key)
    ).fetchone()


def insert_report(database: Connection, data: dict) -> int:
    cursor = database.execute(
        """INSERT INTO repair_ticket
           (student_id, category_id, title, description, phone, room_snapshot,
            category_snapshot, status, request_key, created_at)
           VALUES (:student_id, :category_id, :title, :description, :phone, :room_snapshot,
                   :category_snapshot, 'OPEN', :request_key, :created_at)""",
        data,
    )
    return cursor.lastrowid


def claim(database: Connection, ticket_id: int, version: int, worker_id: int, time: str) -> bool:
    cursor = database.execute(
        """UPDATE repair_ticket SET worker_id = ?, claimed_at = ?, status = 'IN_PROGRESS', version = version + 1
           WHERE id = ? AND version = ? AND status = 'OPEN' AND worker_id IS NULL""",
        (worker_id, time, ticket_id, version),
    )
    return cursor.rowcount == 1


def complete(database: Connection, ticket_id: int, version: int, worker_id: int) -> bool:
    return (
        database.execute(
            """UPDATE repair_ticket SET status = 'PENDING_CONFIRM', version = version + 1
           WHERE id = ? AND version = ? AND status = 'IN_PROGRESS' AND worker_id = ?""",
            (ticket_id, version, worker_id),
        ).rowcount
        == 1
    )


def confirm(database: Connection, ticket_id: int, version: int, student_id: int) -> bool:
    return (
        database.execute(
            """UPDATE repair_ticket SET status = 'COMPLETED', version = version + 1
           WHERE id = ? AND version = ? AND status = 'PENDING_CONFIRM' AND student_id = ?""",
            (ticket_id, version, student_id),
        ).rowcount
        == 1
    )


def completion(database: Connection, ticket_id: int) -> Row | None:
    return database.execute(
        "SELECT * FROM completion_record WHERE ticket_id = ?", (ticket_id,)
    ).fetchone()


def confirmation(database: Connection, ticket_id: int) -> Row | None:
    return database.execute(
        "SELECT * FROM confirmation_record WHERE ticket_id = ?", (ticket_id,)
    ).fetchone()


def save_completion(database: Connection, ticket_id: int, note: str, time: str) -> None:
    database.execute(
        "INSERT INTO completion_record (ticket_id, note, submitted_at) VALUES (?, ?, ?)",
        (ticket_id, note, time),
    )


def save_confirmation(database: Connection, ticket_id: int, time: str) -> None:
    database.execute(
        "INSERT INTO confirmation_record (ticket_id, confirmed_at) VALUES (?, ?)", (ticket_id, time)
    )


def event(
    database: Connection, ticket_id: int, actor_id: int, action: str, time: str, detail: str = ""
) -> None:
    database.execute(
        "INSERT INTO ticket_event (ticket_id, actor_id, action, occurred_at,detail) VALUES (?, ?, ?, ?,?)",
        (ticket_id, actor_id, action, time, detail),
    )


def matching_category(database: Connection, worker_id: int, category_id: int) -> bool:
    return (
        database.execute(
            """SELECT 1 FROM worker_category wc JOIN fault_category c ON c.id = wc.category_id
           WHERE wc.worker_id = ? AND wc.category_id = ? AND c.enabled = 1""",
            (worker_id, category_id),
        ).fetchone()
        is not None
    )


def worklist(
    database: Connection,
    actor: Row,
    scope: str,
    page: int,
    size: int,
    status: str = "",
    ticket_id: int | None = None,
) -> dict:
    if actor["role"] == "STUDENT":
        where, parameters = "t.student_id = ?", [actor["id"]]
    elif actor["role"] == "WORKER" and scope == "available":
        where, parameters = (
            """t.status = 'OPEN' AND EXISTS (
            SELECT 1 FROM worker_category wc JOIN fault_category c ON c.id = wc.category_id
            WHERE wc.worker_id = ? AND wc.category_id = t.category_id AND c.enabled = 1)""",
            [actor["id"]],
        )
    elif actor["role"] == "WORKER":
        where, parameters = "t.worker_id = ?", [actor["id"]]
    else:
        where, parameters = "1 = 1", []
    if status:
        where += " AND t.status = ?"
        parameters.append(status)
    if ticket_id is not None:
        where += " AND t.id = ?"
        parameters.append(ticket_id)
    # Only fixed predicates above are interpolated; every user value is bound separately.
    total = database.execute(
        f"SELECT COUNT(*) FROM repair_ticket t WHERE {where}", parameters
    ).fetchone()[0]
    rows = database.execute(
        f"""SELECT t.id, t.title, t.room_snapshot, t.category_snapshot, t.status, t.created_at
            FROM repair_ticket t WHERE {where} ORDER BY t.created_at DESC, t.id DESC
            LIMIT ? OFFSET ?""",
        [*parameters, size, (page - 1) * size],
    ).fetchall()
    return {"items": [dict(row) for row in rows], "total": total, "page": page, "size": size}


def history(database: Connection, ticket_id: int) -> list[dict]:
    return [
        dict(row)
        for row in database.execute(
            """SELECT e.action,e.detail, e.occurred_at, u.name AS actor_name, u.role AS actor_role
           FROM ticket_event e JOIN app_user u ON u.id = e.actor_id
           WHERE e.ticket_id = ? ORDER BY e.occurred_at, e.id""",
            (ticket_id,),
        )
    ]


def photo(db, ticket_id):
    row = db.execute("SELECT image FROM ticket_photo WHERE ticket_id=?", (ticket_id,)).fetchone()
    return row[0] if row else None


def rating(db, ticket_id):
    row = db.execute("SELECT * FROM ticket_rating WHERE ticket_id=?", (ticket_id,)).fetchone()
    return dict(row) if row else None


def candidates(db, ticket):
    return db.execute(
        """SELECT u.id,u.name FROM app_user u
        JOIN worker_category w ON w.worker_id=u.id JOIN fault_category c ON w.category_id=c.id
        WHERE u.role='WORKER' AND u.enabled=1 AND c.enabled=1 AND c.id=? AND u.id!=?
        ORDER BY u.name,u.id""",
        (ticket["category_id"], ticket["worker_id"] or 0),
    ).fetchall()


def assignments(db, ticket_id):
    return db.execute(
        """SELECT a.*,u.name AS admin_name,f.name AS former,w.name AS worker
        FROM ticket_assignment a JOIN app_user u ON a.admin_id=u.id
        LEFT JOIN app_user f ON a.from_id=f.id JOIN app_user w ON a.to_id=w.id
        WHERE a.ticket_id=? ORDER BY a.id""",
        (ticket_id,),
    ).fetchall()
