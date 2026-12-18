from io import BytesIO

import pytest
from PIL import Image
from test_tickets import REPORT, actor, login
from test_tickets import configured as configured
from test_tickets import ticket_id as ticket_id

from app.db import get_db
from app.ticket_service import TicketError, TicketQueryService, TicketService


def test_dispatch_permissions(configured, ticket_id):
    with configured.app_context():
        admin = TicketService(actor(3))
        with pytest.raises(TicketError):
            TicketService(actor(1)).assign(ticket_id, 0, 2, "")
        with pytest.raises(TicketError):
            admin.assign(ticket_id, 0, 1, "")
        admin.assign(ticket_id, 0, 2, "")
        for v, w, r in [(0, 5, "过期"), (1, 2, "相同"), (1, 5, "")]:
            with pytest.raises(TicketError):
                admin.assign(ticket_id, v, w, r)
        admin.assign(ticket_id, 1, 5, "换班")
        with pytest.raises(TicketError):
            TicketQueryService(actor(2)).get_ticket(ticket_id)
        with pytest.raises(TicketError):
            TicketService(actor(2)).submit_completion(ticket_id, 2, "完工")
        assert len(TicketQueryService(actor(5)).get_ticket(ticket_id)["assignments"]) == 2
        TicketService(actor(5)).submit_completion(ticket_id, 2, "完工")
        with pytest.raises(TicketError):
            admin.assign(ticket_id, 3, 2, "更换")


def test_rating_limits(configured, ticket_id):
    with configured.app_context():
        student = TicketService(actor(1))
        with pytest.raises(TicketError):
            student.rate(ticket_id, 0, 5, "")
        TicketService(actor(3)).assign(ticket_id, 0, 2, "")
        TicketService(actor(2)).submit_completion(ticket_id, 1, "完成")
        student.confirm_ticket(ticket_id, 2)
        for user, stars in [(4, 5), (2, 3), (1, 0), (1, 6)]:
            with pytest.raises(TicketError):
                TicketService(actor(user)).rate(ticket_id, 3, stars, "")
        student.rate(ticket_id, 3, 4, "很好")
        with pytest.raises(TicketError):
            student.rate(ticket_id, 4, 2, "更改")
        assert TicketQueryService(actor(2)).get_ticket(ticket_id)["rating"]["stars"] == 4


def image():
    f = BytesIO()
    Image.new("RGB", (30, 30), "red").save(f, "PNG")
    f.seek(0)
    return f, "test.png"


def test_photo_and_assignment(configured, client, submit):
    login(submit)
    url = "/tickets/1"
    for content in [b"invalid", b"0" * (2 * 1024 * 1024 + 1)]:
        assert (
            submit("/tickets/new", {**REPORT, "photo": (BytesIO(content), "a.jpg")}).status_code
            == 400
        )
    for _ in range(2):
        assert submit("/tickets/new", {**REPORT, "photo": image()}).status_code == 303
    assert client.get(url + "/photo").mimetype == "image/jpeg"
    assert submit("/tickets/new", REPORT).status_code == 409
    login(submit, "student002")
    assert client.get(url + "/photo").status_code == 404
    login(submit, "worker001", "Worker@123")
    assert client.get(url + "/photo").status_code == 404
    login(submit, "admin001", "Admin@123")
    assert "派单" in client.get(url).get_data(as_text=True)
    assert submit(url + "/assign", {"version": "0", "worker_id": "2"}).status_code == 303
    login(submit, "worker001", "Worker@123")
    assert client.get(url + "/photo").status_code == 200
    with configured.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM ticket_photo").fetchone()[0] == 1


def test_reassign_after_rework_and_rate(configured, client, submit, tmp_path):
    from app.maintenance import backup_database, inspect_database, restore_database

    login(submit)
    url = "/tickets/1"
    assert submit("/tickets/new", {**REPORT, "photo": image()}).status_code == 303

    def post(action, v, **values):
        assert submit(url + "/" + action, {"version": str(v), **values}).status_code == 303

    login(submit, "admin001", "Admin@123")
    html = client.get(url).get_data(as_text=True)
    assert "驳回申请" in html and "派单" in html
    post("assign", 0, worker_id="2")
    login(submit, "worker001", "Worker@123")
    post("completion", 1, note="第一轮处理")
    login(submit)
    post("rework", 2, reason="仍漏水")
    login(submit, "admin001", "Admin@123")
    post("assign", 3, worker_id="5", assignment_reason="换班")
    login(submit, "worker001", "Worker@123")
    assert client.get(url + "/photo").status_code == 404
    login(submit, "worker002", "Worker@123")
    assert client.get(url + "/photo").status_code == 200
    post("completion", 4, note="第二轮处理")
    login(submit)
    post("confirm", 5)
    post("rate", 6, stars="5", comment="维修满意")
    html = client.get(url).get_data(as_text=True)
    assert all(x in html for x in ("维修满意", "第一轮处理", "第二轮处理", "仍漏水", "换班"))
    backup = backup_database(configured.config["DATABASE"])
    restored = tmp_path / "restored.sqlite3"
    restore_database(backup, restored)
    counts = inspect_database(restored)["counts"]
    assert (
        counts["ticket_photo"] == counts["ticket_rating"] == 1 and counts["ticket_assignment"] == 2
    )
