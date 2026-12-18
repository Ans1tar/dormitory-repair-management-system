import pytest
from test_tickets import actor
from test_tickets import configured as configured
from test_tickets import ticket_id as ticket_id

from app.ticket_service import TicketError, TicketQueryService, TicketService


@pytest.mark.parametrize(
    "action,account,status", [("withdraw", 1, "WITHDRAWN"), ("reject", 3, "REJECTED")]
)
def test_close_open_ticket(configured, ticket_id, action, account, status):
    with configured.app_context():
        for invalid in [2, 4, 3 if account == 1 else 1]:
            with pytest.raises(TicketError):
                TicketService(actor(invalid)).decide(ticket_id, 0, action, "原因")
        service = TicketService(actor(account))
        with pytest.raises(TicketError):
            service.decide(ticket_id, 9, action, "原因")
        service.decide(ticket_id, 0, action, "提交有误")
        with pytest.raises(TicketError):
            TicketService(actor(2)).claim_ticket(ticket_id, 0)
        with pytest.raises(TicketError):
            service.decide(ticket_id, 0, action, "原因")
        view = TicketQueryService(actor(1))
        assert view.list_tickets("mine", status=status)["total"] == 1
        assert view.get_ticket(ticket_id)["history"][-1]["detail"] == "提交有误"
        assert not TicketQueryService(actor(2)).list_tickets("available")["total"]


def test_rework_multiple_rounds(configured, ticket_id):
    with configured.app_context():
        student, worker = TicketService(actor(1)), TicketService(actor(2))
        worker.claim_ticket(ticket_id, 0)
        with pytest.raises(TicketError):
            student.decide(ticket_id, 1, "withdraw", "撤销")
        for i in [1, 3]:
            worker.submit_completion(ticket_id, i, f"维修第{i}次")
            with pytest.raises(TicketError):
                student.decide(ticket_id, i + 1, "rework", " ")
            student.decide(ticket_id, i + 1, "rework", "仍漏水")
            with pytest.raises(TicketError):
                student.confirm_ticket(ticket_id, i + 1)
            with pytest.raises(TicketError):
                worker.submit_completion(ticket_id, i, "旧页面")
        worker.submit_completion(ticket_id, 5, "已换新")
        student.confirm_ticket(ticket_id, 6)
        view = TicketQueryService(actor(1)).get_ticket(ticket_id)
        assert view["status"] == "COMPLETED"
        assert [e["detail"] for e in view["history"] if e["action"] == "COMPLETE"] == [
            "维修第1次",
            "维修第3次",
            "已换新",
        ]


def test_reject_form(configured, ticket_id, client, admin):
    url = f"/tickets/{ticket_id}"
    assert "驳回" in client.get(url).get_data(as_text=True)
    assert admin(url + "/reject", {"version": "0"}).status_code == 400
    assert admin(url + "/reject", {"version": "0", "reason": "错误地点"}).status_code == 303
    assert "错误地点" in client.get(url).get_data(as_text=True)


def test_legacy_upgrade_retains_completed_work(configured, ticket_id):
    from app.db import get_db, init_db

    with configured.app_context():
        worker = TicketService(actor(2))
        worker.claim_ticket(ticket_id, 0)
        worker.submit_completion(ticket_id, 1, "迁移前完工")
        db = get_db()
        db.execute("ALTER TABLE ticket_event DROP COLUMN detail")
        db.commit()
        init_db()
        init_db()
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        TicketService(actor(1)).decide(ticket_id, 2, "rework", "仍有问题")
        assert (
            TicketQueryService(actor(1)).get_ticket(ticket_id)["history"][2]["detail"]
            == "迁移前完工"
        )
