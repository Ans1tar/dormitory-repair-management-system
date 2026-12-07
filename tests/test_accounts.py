from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from test_tickets import actor
from test_tickets import configured as configured
from test_tickets import ticket_id as ticket_id
from werkzeug.security import check_password_hash

from app.account_service import AccountService
from app.db import get_db
from app.reference_service import ReferenceError
from app.ticket_service import TicketError, TicketService


def test_create_and_update_accounts(configured, admin, client):
    data = {
        "login_name": "newstudent",
        "name": "新学生",
        "role": "STUDENT",
        "room_id": "1",
        "password": "Initial@123",
    }
    response = admin("/accounts/new", data=data)
    assert response.status_code == 303
    assert admin("/accounts/new", data=data).status_code == 409
    with configured.app_context():
        row = get_db().execute("SELECT * FROM app_user WHERE login_name='newstudent'").fetchone()
        account_id = row["id"]
        assert row["room_id"] == 1 and check_password_hash(row["password_hash"], "Initial@123")
        assert row["password_hash"] != "Initial@123"
    assert (
        admin(
            f"/accounts/{account_id}/edit", data={**data, "name": "更新姓名", "password": "ignored"}
        ).status_code
        == 303
    )
    assert (
        admin(
            f"/accounts/{account_id}/edit", data={**data, "role": "ADMIN", "room_id": ""}
        ).status_code
        == 400
    )
    body = client.get("/accounts").get_data(as_text=True)
    assert "更新姓名" in body and "Initial@123" not in body and "scrypt:" not in body
    assert "更新姓名" in client.get(f"/accounts/{account_id}/edit").get_data(as_text=True)


@pytest.mark.parametrize(
    "patch",
    [
        {"login_name": ""},
        {"name": " "},
        {"name": "字" * 51},
        {"role": "OTHER"},
        {"room_id": ""},
        {"room_id": "999"},
        {"password": ""},
        {"password": "p" * 129},
    ],
)
def test_account_creation_validation(configured, admin, patch):
    data = {
        "login_name": "newstudent",
        "name": "新学生",
        "role": "STUDENT",
        "room_id": "1",
        "password": "Initial@123",
    }
    assert admin("/accounts/new", data={**data, **patch}).status_code == 400
    with configured.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM app_user").fetchone()[0] == 5


def test_worker_and_admin_need_no_student_room(configured, admin):
    data = {
        "login_name": "newworker",
        "name": "新工人",
        "role": "WORKER",
        "room_id": "1",
        "password": "Initial@123",
    }
    assert admin("/accounts/new", data=data).status_code == 400
    assert admin("/accounts/new", data={**data, "room_id": ""}).status_code == 303
    assert (
        admin(
            "/accounts/new", data={**data, "login_name": "newadmin", "role": "ADMIN", "room_id": ""}
        ).status_code
        == 303
    )


def test_last_admin_protection(configured, admin):
    assert admin("/accounts/3/enabled", data={"enabled": "0"}).status_code == 409
    admin(
        "/accounts/new",
        data={
            "login_name": "admin2",
            "name": "其他管理员",
            "role": "ADMIN",
            "password": "Other@123",
        },
    )
    assert admin("/accounts/3/enabled", data={"enabled": "0"}).status_code == 303


def test_worker_can_only_be_disabled_after_confirmation(configured, ticket_id, admin):
    with configured.app_context():
        worker = TicketService(actor(2))
        worker.claim_ticket(ticket_id, 0)
    assert admin("/accounts/2/enabled", data={"enabled": "0"}).status_code == 409
    with configured.app_context():
        TicketService(actor(2)).submit_completion(ticket_id, 1, "已修复")
    assert admin("/accounts/2/enabled", data={"enabled": "0"}).status_code == 409
    with configured.app_context():
        TicketService(actor(1)).confirm_ticket(ticket_id, 2)
    assert admin("/accounts/2/enabled", data={"enabled": "0"}).status_code == 303
    assert admin("/accounts/2/enabled", data={"enabled": "1"}).status_code == 303


def test_account_and_audit_pages_are_admin_only(configured, client, submit):
    assert client.get("/accounts").status_code == 302
    submit("/login", data={"login_name": "student001", "password": "Student@123"})
    for path in ["/accounts", "/accounts/new", "/accounts/2/edit", "/accounts/audit"]:
        assert client.get(path).status_code == 403
    assert submit("/accounts/2/enabled", data={"enabled": "0"}).status_code == 403


def test_logout_cookie_cannot_be_replayed(configured, client, submit):
    submit("/login", data={"login_name": "student001", "password": "Student@123"})
    cookie = client.get_cookie("session").value
    assert client.get("/dashboard").status_code == 200
    submit("/logout")
    attacker = configured.test_client()
    attacker.set_cookie("session", cookie)
    assert attacker.get("/dashboard").status_code == 302


def test_disabled_then_reenabled_account_does_not_restore_old_session(configured, client, submit):
    submit("/login", data={"login_name": "student001", "password": "Student@123"})
    cookie = client.get_cookie("session").value
    with configured.app_context():
        admin = AccountService(actor(3))
        admin.set_enabled(1, 0)
        admin.set_enabled(1, 1)
    client.set_cookie("session", cookie)
    assert client.get("/dashboard").status_code == 302


def test_expired_session_is_rejected(configured, client, submit):
    submit("/login", data={"login_name": "student001", "password": "Student@123"})
    with configured.app_context():
        get_db().execute("UPDATE auth_session SET expires_at = '2000-01-01T00:00:00+00:00'")
        get_db().commit()
    assert client.get("/dashboard").status_code == 302


def test_audit_has_success_failure_and_no_credentials(configured, admin, client):
    secret = "DoNotLogThis!"
    data = {"login_name": "newadmin", "name": "新管理员", "role": "ADMIN", "password": secret}
    admin("/accounts/new", data=data)
    admin("/accounts/new", data=data)
    body = client.get("/accounts/audit").get_data(as_text=True)
    assert "新增账号" in body and "HTTP_409" in body and secret not in body
    with configured.app_context():
        logs = get_db().execute("SELECT * FROM audit_log").fetchall()
        assert any(row["result"] == "OK" for row in logs)
        assert any(row["result"] == "HTTP_409" for row in logs)
        assert secret not in str([dict(row) for row in logs])


def test_disable_and_claim_race(configured, ticket_id):
    barrier = Barrier(2)

    def run(disable):
        with configured.app_context():
            who = actor(3 if disable else 2)
            barrier.wait(timeout=5)
            try:
                if disable:
                    AccountService(who).set_enabled(2, 0)
                else:
                    TicketService(who).claim_ticket(ticket_id, 0)
                return "disabled" if disable else "claimed"
            except (ReferenceError, TicketError):
                return "rejected"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, [True, False]))
    assert results in (["disabled", "rejected"], ["rejected", "claimed"])
    with configured.app_context():
        row = get_db().execute("SELECT worker_id FROM repair_ticket").fetchone()
        if row["worker_id"] == 2:
            assert actor(2)["enabled"] == 1


def test_response_privacy_headers_and_csrf(configured, admin, client):
    response = client.get("/accounts")
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert client.post("/accounts/new", data={}).status_code == 400
    assert admin("/accounts/3/enabled", data={"enabled": "bad"}).status_code == 400
    assert client.get("/accounts/999/edit").status_code == 404
