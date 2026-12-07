import sqlite3
from contextlib import closing

import pytest
from werkzeug.security import generate_password_hash

from app import create_app
from app.db import get_db
from app.reference_service import ReferenceError, ReferenceService
from app.ticket_service import TicketService


def add_room(admin, building="A", number="101", enabled="1"):
    return admin(
        "/reference/rooms/new",
        data={"building_code": building, "room_no": number, "enabled": enabled},
    )


def add_category(admin, name="水电", enabled="1"):
    return admin("/reference/categories/new", data={"name": name, "enabled": enabled})


@pytest.mark.parametrize("page", ["rooms", "categories", "workers", "students"])
def test_admin_pages_require_login(client, page):
    response = client.get(f"/reference/{page}")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


@pytest.mark.parametrize(
    "role,password", [("student001", "Student@123"), ("worker001", "Worker@123")]
)
def test_non_admin_cannot_read_or_write_reference_pages(client, submit, role, password):
    submit("/login", data={"login_name": role, "password": password})
    for path in ["rooms", "categories", "workers", "students"]:
        assert client.get(f"/reference/{path}").status_code == 403
    assert add_room(submit).status_code == 403


def test_room_create_edit_disable_preserves_identity(app, client, admin):
    assert add_room(admin, " A ", " 101 ").status_code == 303
    assert add_room(admin).status_code == 409
    assert "A" in client.get("/reference/rooms").get_data(as_text=True)
    response = admin(
        "/reference/rooms/1/edit", data={"building_code": "B", "room_no": "102", "enabled": "0"}
    )
    assert response.status_code == 303
    with app.app_context():
        row = get_db().execute("SELECT * FROM dorm_room").fetchone()
        assert (row["id"], row["building_code"], row["room_no"], row["enabled"]) == (
            1,
            "B",
            "102",
            0,
        )
        assert get_db().execute("SELECT COUNT(*) FROM dorm_room").fetchone()[0] == 1


@pytest.mark.parametrize(
    "building,number", [(" ", "101"), ("A" * 31, "101"), ("A", ""), ("A", "1" * 21)]
)
def test_room_validation(app, admin, building, number):
    assert add_room(admin, building, number).status_code == 400
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM dorm_room").fetchone()[0] == 0


def test_category_unique_validation_and_enablement(app, admin):
    assert add_category(admin, " 水电 ").status_code == 303
    assert add_category(admin).status_code == 409
    for invalid in [" ", "水" * 51]:
        assert add_category(admin, invalid).status_code == 400
    assert (
        admin("/reference/categories/1/edit", data={"name": "水电维修", "enabled": "0"}).status_code
        == 303
    )
    with app.app_context():
        row = get_db().execute("SELECT * FROM fault_category").fetchone()
        assert (row["id"], row["name"], row["enabled"]) == (1, "水电维修", 0)


def test_invalid_status_and_missing_records(client, admin):
    assert add_room(admin, enabled="2").status_code == 400
    assert add_category(admin, enabled="yes").status_code == 400
    assert client.get("/reference/rooms/999999999999999999999999/edit").status_code == 404
    for path in ["rooms/999/edit", "categories/999/edit", "workers/1/edit", "students/2/edit"]:
        assert client.get(f"/reference/{path}").status_code == 404


def test_worker_categories_are_atomic_and_role_checked(app, admin):
    add_category(admin)
    add_category(admin, "木工")
    path = "/reference/workers/2/edit"
    assert admin(path, data={"category_ids": ["1", "1", "2"]}).status_code == 303
    assert admin(path, data={"category_ids": ["1", "999"]}).status_code == 400
    assert admin(path, data={"category_ids": ["bad"]}).status_code == 400
    assert admin(path, data={"category_ids": ["9" * 30]}).status_code == 400
    with app.app_context():
        rows = (
            get_db()
            .execute("SELECT category_id FROM worker_category ORDER BY category_id")
            .fetchall()
        )
        assert [row[0] for row in rows] == [1, 2]
        actor = get_db().execute("SELECT * FROM app_user WHERE id = 3").fetchone()
        with pytest.raises(ReferenceError):
            ReferenceService(actor).set_worker_categories(1, {1})
    assert admin(path, data={}).status_code == 303


def test_disabled_category_cannot_be_added_but_existing_mapping_can_be_retained(app, admin):
    add_category(admin)
    path = "/reference/workers/2/edit"
    assert admin(path, data={"category_ids": ["1"]}).status_code == 303
    admin("/reference/categories/1/edit", data={"name": "水电", "enabled": "0"})
    assert admin(path, data={"category_ids": ["1"]}).status_code == 303
    assert admin(path, data={}).status_code == 303
    assert admin(path, data={"category_ids": ["1"]}).status_code == 400
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM worker_category").fetchone()[0] == 0


@pytest.mark.parametrize("state", ["IN_PROGRESS", "PENDING_CONFIRM"])
def test_unfinished_ticket_prevents_scope_removal(app, admin, state):
    add_category(admin)
    add_category(admin, "木工")
    path = "/reference/workers/2/edit"
    admin(path, data={"category_ids": ["1", "2"]})
    add_room(admin)
    admin("/reference/students/1/edit", data={"room_id": "1"})
    with app.app_context():
        database = get_db()
        student = database.execute("SELECT * FROM app_user WHERE id = 1").fetchone()
        worker = database.execute("SELECT * FROM app_user WHERE id = 2").fetchone()
        ticket = TicketService(student).create_report(
            "水龙头漏水", 1, "宿舍水龙头持续漏水，需要维修。", "13800000000", "m2-integration"
        )["data"]
        TicketService(worker).claim_ticket(ticket["id"], 0)
        if state == "PENDING_CONFIRM":
            TicketService(worker).submit_completion(ticket["id"], 1, "已维修")
    assert admin(path, data={"category_ids": ["2"]}).status_code == 409
    with app.app_context():
        database = get_db()
        assert database.execute("SELECT COUNT(*) FROM worker_category").fetchone()[0] == 2
        worker = database.execute("SELECT * FROM app_user WHERE id = 2").fetchone()
        student = database.execute("SELECT * FROM app_user WHERE id = 1").fetchone()
        if state == "IN_PROGRESS":
            TicketService(worker).submit_completion(ticket["id"], 1, "已维修")
        TicketService(student).confirm_ticket(ticket["id"], 2)
    assert admin(path, data={"category_ids": ["2"]}).status_code == 303


def test_student_room_assignment_and_disabled_room_rule(app, admin):
    add_room(admin)
    path = "/reference/students/1/edit"
    assert admin(path, data={"room_id": "1"}).status_code == 303
    assert admin(path, data={"room_id": "999"}).status_code == 400
    assert admin(path, data={"room_id": "invalid"}).status_code == 400
    admin("/reference/rooms/1/edit", data={"building_code": "A", "room_no": "101", "enabled": "0"})
    assert admin(path, data={"room_id": "1"}).status_code == 303
    with app.app_context():
        database = get_db()
        assert database.execute("SELECT room_id FROM app_user WHERE id = 1").fetchone()[0] == 1
        database.execute("UPDATE app_user SET room_id = NULL WHERE id = 1")
        database.commit()
    assert admin(path, data={"room_id": "1"}).status_code == 400


def test_disabled_worker_and_student_cannot_be_changed(app, admin):
    add_room(admin)
    add_category(admin)
    with app.app_context():
        database = get_db()
        database.execute("UPDATE app_user SET enabled = 0 WHERE role != 'ADMIN'")
        database.commit()
    assert admin("/reference/workers/2/edit", data={"category_ids": ["1"]}).status_code == 400
    assert admin("/reference/students/1/edit", data={"room_id": "1"}).status_code == 400


def test_service_permissions_and_active_reads(app, admin):
    add_room(admin)
    add_room(admin, number="102", enabled="0")
    add_category(admin)
    add_category(admin, "木工", enabled="0")
    with app.app_context():
        student = get_db().execute("SELECT * FROM app_user WHERE id = 1").fetchone()
        service = ReferenceService(student)
        assert [room["room_no"] for room in service.list_rooms()] == ["101"]
        assert [item["name"] for item in service.list_categories()] == ["水电"]
        assert service.get_room(1)["room_no"] == "101"
        with pytest.raises(ReferenceError):
            service.get_room(2)
        for action in [
            lambda: service.save_category(None, "非法", 1),
            lambda: service.list_rooms(True),
        ]:
            with pytest.raises(ReferenceError) as failure:
                action()
            assert failure.value.status == 403


def test_csrf_is_required_and_session_scoped(app, client, admin):
    assert (
        client.post(
            "/reference/rooms/new", data={"building_code": "A", "room_no": "101", "enabled": "1"}
        ).status_code
        == 400
    )
    other = app.test_client()
    other.get("/login")
    with other.session_transaction() as state:
        foreign_token = state["csrf_token"]
    assert client.post("/logout", data={"csrf_token": foreign_token}).status_code == 400
    assert client.get("/dashboard").status_code == 200


def test_m1_database_upgrade_preserves_existing_accounts_and_is_repeatable(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    password_hash = generate_password_hash("Existing@123")
    with closing(sqlite3.connect(path)) as database:
        database.execute(
            "CREATE TABLE app_user (id INTEGER PRIMARY KEY, login_name TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, name TEXT NOT NULL, role TEXT NOT NULL, enabled INTEGER NOT NULL)"
        )
        database.execute(
            "INSERT INTO app_user VALUES (10, 'existing', ?, '原学生', 'STUDENT', 1)",
            (password_hash,),
        )
        database.commit()
    config = {"TESTING": True, "SECRET_KEY": "test", "DATABASE": path}
    for _ in range(2):
        application = create_app(config)
        with application.app_context():
            database = get_db()
            row = database.execute("SELECT * FROM app_user").fetchone()
            assert row["id"] == 10 and row["password_hash"] == password_hash
            assert row["room_id"] is None
            assert database.execute("SELECT COUNT(*) FROM app_user").fetchone()[0] == 1
            assert database.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    backups = list((tmp_path / "backups").glob("before-m2-*.sqlite3"))
    assert len(backups) == 1
    with closing(sqlite3.connect(backups[0])) as backup:
        assert (
            backup.execute("SELECT password_hash FROM app_user WHERE id = 10").fetchone()[0]
            == password_hash
        )
        assert "room_id" not in {row[1] for row in backup.execute("PRAGMA table_info(app_user)")}
