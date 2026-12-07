import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from threading import Barrier

import pytest

from app import create_app
from app.db import get_db
from app.reference_service import ReferenceError, ReferenceService
from app.ticket_service import TicketError, TicketQueryService, TicketService

REPORT = {
    "title": "水龙头漏水",
    "category_id": 1,
    "description": "宿舍洗手台水龙头持续漏水，需要维修。",
    "phone": "13800000000",
    "request_key": "request-one",
}


def actor(account_id):
    return get_db().execute("SELECT * FROM app_user WHERE id = ?", (account_id,)).fetchone()


@pytest.fixture()
def configured(app):
    with app.app_context():
        database = get_db()
        database.execute("INSERT INTO dorm_room (building_code, room_no) VALUES ('A栋', '101')")
        database.execute("INSERT INTO fault_category (name) VALUES ('水电维修'), ('木工维修')")
        database.execute("UPDATE app_user SET room_id = 1 WHERE id = 1")
        database.execute(
            "INSERT INTO app_user (id, login_name, password_hash, name, role, room_id) SELECT 4, 'student002', password_hash, '其他学生', 'STUDENT', 1 FROM app_user WHERE id = 1"
        )
        database.execute(
            "INSERT INTO app_user (id, login_name, password_hash, name, role) SELECT 5, 'worker002', password_hash, '其他工人', 'WORKER' FROM app_user WHERE id = 2"
        )
        database.execute("INSERT INTO worker_category VALUES (2, 1), (5, 1)")
        database.commit()
    return app


@pytest.fixture()
def ticket_id(configured):
    with configured.app_context():
        return TicketService(actor(1)).create_report(**REPORT)["data"]["id"]


def login(submit, name="student001", password="Student@123"):
    return submit("/login", data={"login_name": name, "password": password})


def test_four_step_flow_and_event_integrity(configured, ticket_id):
    with configured.app_context():
        student, worker = TicketService(actor(1)), TicketService(actor(2))
        claimed = worker.claim_ticket(ticket_id, 0)["data"]
        assert (claimed["status"], claimed["version"], claimed["worker_id"]) == (
            "IN_PROGRESS",
            1,
            2,
        )
        completed = worker.submit_completion(ticket_id, 1, " 已更换阀芯，测试无漏水。 ")["data"]
        assert completed["status"] == "PENDING_CONFIRM" and completed["version"] == 2
        confirmed = student.confirm_ticket(ticket_id, 2)["data"]
        assert confirmed["status"] == "COMPLETED" and confirmed["version"] == 3
        assert (
            confirmed["created_at"]
            <= confirmed["claimed_at"]
            <= confirmed["completion"]["submitted_at"]
            <= confirmed["confirmation"]["confirmed_at"]
        )
        events = (
            get_db().execute("SELECT actor_id, action FROM ticket_event ORDER BY id").fetchall()
        )
        assert [tuple(row) for row in events] == [
            (1, "CREATE"),
            (2, "CLAIM"),
            (2, "COMPLETE"),
            (1, "CONFIRM"),
        ]


def test_same_content_retries_never_duplicate_records(configured, ticket_id):
    with configured.app_context():
        student, worker = TicketService(actor(1)), TicketService(actor(2))
        assert student.create_report(**REPORT)["data"]["id"] == ticket_id
        worker.claim_ticket(ticket_id, 0)
        assert worker.claim_ticket(ticket_id, 0)["data"]["version"] == 1
        worker.submit_completion(ticket_id, 1, "已修复")
        assert worker.submit_completion(ticket_id, 1, " 已修复 ")["data"]["version"] == 2
        student.confirm_ticket(ticket_id, 2)
        assert student.confirm_ticket(ticket_id, 2)["data"]["version"] == 3
        assert worker.submit_completion(ticket_id, 1, "已修复")["data"]["version"] == 3
        for table, count in [
            ("repair_ticket", 1),
            ("completion_record", 1),
            ("confirmation_record", 1),
            ("ticket_event", 4),
        ]:
            assert get_db().execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == count


def test_conflicting_replays_are_rejected(configured, ticket_id):
    with configured.app_context():
        with pytest.raises(TicketError) as failure:
            TicketService(actor(1)).create_report(**{**REPORT, "title": "其他故障"})
        assert failure.value.status == 409
        worker = TicketService(actor(2))
        worker.claim_ticket(ticket_id, 0)
        worker.submit_completion(ticket_id, 1, "已修复")
        with pytest.raises(TicketError) as failure:
            worker.submit_completion(ticket_id, 1, "不同说明")
        assert failure.value.status == 409
        assert get_db().execute("SELECT note FROM completion_record").fetchone()[0] == "已修复"


@pytest.mark.parametrize(
    "field,value",
    [
        ("title", " "),
        ("title", "字" * 51),
        ("description", "字" * 9),
        ("description", "字" * 1001),
        ("phone", "23800000000"),
        ("phone", "1380000000a"),
        ("phone", "１３８００００００００"),
        ("category_id", 999),
        ("request_key", ""),
        ("request_key", "x" * 65),
    ],
)
def test_report_input_validation(configured, field, value):
    with configured.app_context():
        with pytest.raises(TicketError):
            TicketService(actor(1)).create_report(**{**REPORT, field: value})
        assert get_db().execute("SELECT COUNT(*) FROM repair_ticket").fetchone()[0] == 0
        assert get_db().execute("SELECT COUNT(*) FROM ticket_event").fetchone()[0] == 0


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE app_user SET room_id = NULL WHERE id = 1",
        "UPDATE dorm_room SET enabled = 0",
        "UPDATE fault_category SET enabled = 0 WHERE id = 1",
    ],
)
def test_report_requires_valid_current_references(configured, sql):
    with configured.app_context():
        get_db().execute(sql)
        get_db().commit()
        with pytest.raises(TicketError):
            TicketService(actor(1)).create_report(**REPORT)


def test_snapshots_and_replay_survive_reference_changes(configured, ticket_id):
    with configured.app_context():
        database = get_db()
        database.execute("UPDATE dorm_room SET building_code = '新楼栋', enabled = 0")
        database.execute("UPDATE fault_category SET name = '新名称', enabled = 0 WHERE id = 1")
        database.commit()
        assert TicketService(actor(1)).create_report(**REPORT)["data"]["id"] == ticket_id
        row = database.execute("SELECT * FROM repair_ticket").fetchone()
        assert row["room_snapshot"] == "A栋 / 101" and row["category_snapshot"] == "水电维修"
        assert TicketQueryService(actor(2)).list_tickets("available")["total"] == 0
        with pytest.raises(TicketError):
            TicketService(actor(2)).claim_ticket(ticket_id, 0)


def test_role_ownership_and_no_skipped_transitions(configured, ticket_id):
    with configured.app_context():
        for action in [
            lambda: TicketService(actor(2)).create_report(**REPORT),
            lambda: TicketService(actor(1)).claim_ticket(ticket_id, 0),
            lambda: TicketService(actor(3)).claim_ticket(ticket_id, 0),
        ]:
            with pytest.raises(TicketError) as failure:
                action()
            assert failure.value.status == 403
        for action in [
            lambda: TicketService(actor(2)).submit_completion(ticket_id, 0, "已修复"),
            lambda: TicketService(actor(1)).confirm_ticket(ticket_id, 0),
        ]:
            with pytest.raises(TicketError):
                action()
        worker = TicketService(actor(2))
        worker.claim_ticket(ticket_id, 0)
        for action in [
            lambda: TicketService(actor(5)).submit_completion(ticket_id, 1, "已修复"),
            lambda: TicketService(actor(4)).confirm_ticket(ticket_id, 1),
        ]:
            with pytest.raises(TicketError) as failure:
                action()
            assert failure.value.status == 404
        with pytest.raises(TicketError) as failure:
            worker.submit_completion(ticket_id, 0, "已修复")
        assert failure.value.status == 409
        for note in [" ", "字" * 1001]:
            with pytest.raises(TicketError):
                worker.submit_completion(ticket_id, 1, note)


def test_disabled_and_unmatched_workers_cannot_claim(configured, ticket_id):
    with configured.app_context():
        database = get_db()
        worker = TicketService(actor(2))
        database.execute("UPDATE app_user SET enabled = 0 WHERE id = 2")
        database.commit()
        with pytest.raises(TicketError) as failure:
            worker.claim_ticket(ticket_id, 0)
        assert failure.value.status == 401
        database.execute("DELETE FROM worker_category WHERE worker_id = 5")
        database.commit()
        with pytest.raises(TicketError) as failure:
            TicketService(actor(5)).claim_ticket(ticket_id, 0)
        assert failure.value.status == 404


def test_read_policy_redacts_contacts_before_claim(configured, ticket_id, client, submit):
    with configured.app_context():
        pool = TicketQueryService(actor(2))
        before = pool.get_ticket(ticket_id)
        assert (
            "phone" not in before and "student_name" not in before and "description" not in before
        )
        assert "phone" not in pool.list_tickets("available")["items"][0]
        with pytest.raises(TicketError) as failure:
            TicketQueryService(actor(4)).get_ticket(ticket_id)
        assert failure.value.status == 404
    login(submit, "worker001", "Worker@123")
    for path in ["/tickets", f"/tickets/{ticket_id}"]:
        response = client.get(path).get_data(as_text=True)
        assert "13800000000" not in response and "张同学" not in response
    with configured.app_context():
        TicketService(actor(2)).claim_ticket(ticket_id, 0)
        assert TicketQueryService(actor(2)).get_ticket(ticket_id)["phone"] == REPORT["phone"]
        with pytest.raises(TicketError):
            TicketQueryService(actor(5)).get_ticket(ticket_id)
    assert REPORT["phone"] in client.get(f"/tickets/{ticket_id}").get_data(as_text=True)


@pytest.mark.parametrize(
    "event_action,stage", [("CREATE", 0), ("CLAIM", 1), ("COMPLETE", 2), ("CONFIRM", 3)]
)
def test_storage_failure_rolls_back_whole_transition(configured, event_action, stage):
    with configured.app_context():
        database = get_db()
        student, worker = TicketService(actor(1)), TicketService(actor(2))
        ticket_id = None
        if stage > 0:
            ticket_id = student.create_report(**REPORT)["data"]["id"]
        if stage > 1:
            worker.claim_ticket(ticket_id, 0)
        if stage > 2:
            worker.submit_completion(ticket_id, 1, "已修复")
        database.execute(
            f"CREATE TRIGGER fail_event BEFORE INSERT ON ticket_event WHEN NEW.action = '{event_action}' BEGIN SELECT RAISE(ABORT, 'storage fault'); END"
        )
        database.commit()
        actions = [
            lambda: student.create_report(**REPORT),
            lambda: worker.claim_ticket(ticket_id, 0),
            lambda: worker.submit_completion(ticket_id, 1, "已修复"),
            lambda: student.confirm_ticket(ticket_id, 2),
        ]
        with pytest.raises(TicketError) as failure:
            actions[stage]()
        assert failure.value.status == 503
        assert "storage fault" not in str(failure.value)
        assert database.execute("SELECT COUNT(*) FROM ticket_event").fetchone()[0] == stage
        if stage == 0:
            assert database.execute("SELECT COUNT(*) FROM repair_ticket").fetchone()[0] == 0
        else:
            assert database.execute("SELECT version FROM repair_ticket").fetchone()[0] == stage - 1
            assert database.execute("SELECT COUNT(*) FROM completion_record").fetchone()[0] == (
                1 if stage == 3 else 0
            )
            assert database.execute("SELECT COUNT(*) FROM confirmation_record").fetchone()[0] == 0


def test_concurrent_claim_has_exactly_one_winner(configured, ticket_id):
    barrier = Barrier(2)

    def claim(worker_id):
        with configured.app_context():
            service = TicketService(actor(worker_id))
            barrier.wait(timeout=5)
            try:
                return service.claim_ticket(ticket_id, 0)["data"]["worker_id"]
            except TicketError as failure:
                return failure.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(claim, [2, 5]))
    assert sum(value in (2, 5) for value in results) == 1
    with configured.app_context():
        assert (
            get_db()
            .execute("SELECT COUNT(*) FROM ticket_event WHERE action = 'CLAIM'")
            .fetchone()[0]
            == 1
        )
        assert get_db().execute("SELECT version FROM repair_ticket").fetchone()[0] == 1


def test_concurrent_report_retries_share_one_ticket(configured):
    barrier = Barrier(2)

    def create(_):
        with configured.app_context():
            service = TicketService(actor(1))
            barrier.wait(timeout=5)
            return service.create_report(**REPORT)["data"]["id"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(create, range(2)))
    assert results[0] == results[1]
    with configured.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM repair_ticket").fetchone()[0] == 1
        assert get_db().execute("SELECT COUNT(*) FROM ticket_event").fetchone()[0] == 1


def test_browser_forms_complete_the_flow(configured, client, submit):
    login(submit)
    assert client.get("/tickets/new").status_code == 200
    data = {**REPORT, "room_snapshot": "伪造宿舍", "student_id": 4, "status": "COMPLETED"}
    response = submit("/tickets/new", data=data)
    assert response.status_code == 303
    detail = response.headers["Location"]
    assert "待接取" in client.get(detail).get_data(as_text=True)
    login(submit, "worker001", "Worker@123")
    assert submit(detail + "/claim", data={"version": "0"}).status_code == 303
    assert (
        submit(detail + "/completion", data={"version": "1", "note": "已修复"}).status_code == 303
    )
    login(submit)
    assert submit(detail + "/confirm", data={"version": "2"}).status_code == 303
    body = client.get(detail).get_data(as_text=True)
    assert "已完成" in body and "已修复" in body and "确认时间" in body
    assert "伪造宿舍" not in body
    assert client.post(detail + "/confirm", data={"version": "2"}).status_code == 400


def test_http_access_and_invalid_parameters(configured, client, submit, ticket_id):
    assert client.get("/tickets").status_code == 302
    login(submit)
    for page in ["-1", "0", "abc", "9" * 20]:
        assert client.get(f"/tickets?page={page}").status_code == 400
    assert client.get("/tickets?scope=all").status_code == 403
    assert client.get("/tickets/999999999999999999999999").status_code == 404
    assert submit(f"/tickets/{ticket_id}/confirm", data={"version": "bad"}).status_code == 400
    login(submit, "worker001", "Worker@123")
    assert client.get("/tickets/new").status_code == 403
    assert client.get("/tickets/999").status_code == 404
    assert submit(f"/tickets/{ticket_id}/claim", data={"version": "1"}).status_code == 409


def test_rendered_text_is_escaped(configured, client, submit):
    login(submit)
    response = submit(
        "/tickets/new", data={**REPORT, "title": "<script>alert(1)</script>"}, follow_redirects=True
    )
    body = response.get_data(as_text=True)
    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;" in body


def test_utc_clock_rollback_never_reverses_workflow_time(configured, ticket_id, monkeypatch):
    class EarlierClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2000, 1, 1, tzinfo=UTC)

    monkeypatch.setattr("app.ticket_service.datetime", EarlierClock)
    with configured.app_context():
        worker = TicketService(actor(2))
        claimed = worker.claim_ticket(ticket_id, 0)["data"]
        completed = worker.submit_completion(ticket_id, 1, "已修复")["data"]
        confirmed = TicketService(actor(1)).confirm_ticket(ticket_id, 2)["data"]
        assert (
            claimed["created_at"]
            <= claimed["claimed_at"]
            <= completed["completion"]["submitted_at"]
            <= confirmed["confirmation"]["confirmed_at"]
        )


def test_m2_upgrade_preserves_references_and_backs_up_once(tmp_path):
    path = tmp_path / "m2.sqlite3"
    with closing(sqlite3.connect(path)) as database:
        database.executescript("""CREATE TABLE dorm_room (id INTEGER PRIMARY KEY, building_code TEXT, room_no TEXT, enabled INTEGER);
        INSERT INTO dorm_room VALUES (9, '旧楼', '201', 1);
        CREATE TABLE app_user (id INTEGER PRIMARY KEY, login_name TEXT, password_hash TEXT, name TEXT, role TEXT, room_id INTEGER, enabled INTEGER);
        INSERT INTO app_user VALUES (10, 'legacy', 'original-hash', '原用户', 'STUDENT', 9, 1);""")
        database.commit()
    config = {"TESTING": True, "DATABASE": path, "SECRET_KEY": "test"}
    for _ in range(2):
        app = create_app(config)
        with app.app_context():
            row = get_db().execute("SELECT * FROM app_user WHERE id = 10").fetchone()
            assert row["room_id"] == 9 and row["password_hash"] == "original-hash"
    assert len(list((tmp_path / "backups").glob("before-m3-*.sqlite3"))) == 1


@pytest.mark.parametrize("action", ["complete", "confirm"])
def test_concurrent_replays_of_final_steps(configured, ticket_id, action):
    with configured.app_context():
        worker = TicketService(actor(2))
        worker.claim_ticket(ticket_id, 0)
        if action == "confirm":
            worker.submit_completion(ticket_id, 1, "已修复")
    barrier = Barrier(2)

    def run(_):
        with configured.app_context():
            service = TicketService(actor(2 if action == "complete" else 1))
            barrier.wait(timeout=5)
            return (
                service.submit_completion(ticket_id, 1, "已修复")
                if action == "complete"
                else service.confirm_ticket(ticket_id, 2)
            )["data"]["version"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, range(2)))
    version = 2 if action == "complete" else 3
    assert results == [version, version]
    with configured.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM ticket_event").fetchone()[0] == version + 1


def test_scope_maintenance_race_preserves_claim_eligibility(configured, ticket_id):
    barrier = Barrier(2)

    def claim():
        with configured.app_context():
            service = TicketService(actor(2))
            barrier.wait(timeout=5)
            try:
                service.claim_ticket(ticket_id, 0)
                return "claimed"
            except TicketError:
                return "claim-rejected"

    def remove():
        with configured.app_context():
            service = ReferenceService(actor(3))
            barrier.wait(timeout=5)
            try:
                service.set_worker_categories(2, set())
                return "removed"
            except ReferenceError:
                return "remove-rejected"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(claim), pool.submit(remove)]
        results = [future.result(timeout=10) for future in results]
    assert results in (["claimed", "remove-rejected"], ["claim-rejected", "removed"])
    with configured.app_context():
        row = get_db().execute("SELECT worker_id FROM repair_ticket").fetchone()
        if row["worker_id"] == 2:
            assert (
                get_db()
                .execute("SELECT COUNT(*) FROM worker_category WHERE worker_id = 2")
                .fetchone()[0]
                == 1
            )


def test_lists_are_paged_scoped_and_exclude_other_accounts(configured, client, submit):
    with configured.app_context():
        student = TicketService(actor(1))
        for number in range(21):
            student.create_report(**{**REPORT, "request_key": f"page-{number}"})
        TicketService(actor(4)).create_report(**REPORT)
        query = TicketQueryService(actor(1))
        page1, page2 = query.list_tickets("mine", 1), query.list_tickets("mine", 2)
        assert page1["total"] == 21 and len(page1["items"]) == 20 and len(page2["items"]) == 1
        assert not ({row["id"] for row in page1["items"]} & {row["id"] for row in page2["items"]})
        assert TicketQueryService(actor(2)).list_tickets("available")["total"] == 22
        assert TicketQueryService(actor(2)).list_tickets("mine")["total"] == 0
        assert TicketQueryService(actor(3)).list_tickets("all")["total"] == 22
    login(submit)
    assert "下一页" in client.get("/tickets").get_data(as_text=True)
    assert "上一页" in client.get("/tickets?page=2").get_data(as_text=True)


def test_validation_errors_keep_input_and_request_identity(configured, client, submit):
    login(submit)
    response = submit("/tickets/new", data={**REPORT, "description": "太短"})
    assert response.status_code == 400
    body = response.get_data(as_text=True)
    assert REPORT["title"] in body and REPORT["request_key"] in body
    assert submit("/tickets/new", data=REPORT).status_code == 303
    login(submit, "worker001", "Worker@123")
    assert submit("/tickets/1/claim", data={"version": "0"}).status_code == 303
    response = submit("/tickets/1/completion", data={"version": "0", "note": "已检查待重新提交"})
    assert response.status_code == 409 and "已检查待重新提交" in response.get_data(as_text=True)


def test_disabled_student_cannot_confirm_and_admin_is_read_only(configured, ticket_id):
    with configured.app_context():
        worker = TicketService(actor(2))
        worker.claim_ticket(ticket_id, 0)
        worker.submit_completion(ticket_id, 1, "已修复")
        student = TicketService(actor(1))
        get_db().execute("UPDATE app_user SET enabled = 0 WHERE id = 1")
        get_db().commit()
        with pytest.raises(TicketError) as failure:
            student.confirm_ticket(ticket_id, 2)
        assert failure.value.status == 401
        admin = TicketQueryService(actor(3)).get_ticket(ticket_id)
        assert not any(admin[key] for key in ["can_claim", "can_complete", "can_confirm"])
        assert admin["completion"]["note"] == "已修复"
        assert get_db().execute("SELECT COUNT(*) FROM confirmation_record").fetchone()[0] == 0


def test_exact_report_length_limits_are_accepted(configured):
    with configured.app_context():
        service = TicketService(actor(1))
        minimum = service.create_report(
            **{**REPORT, "title": "字", "description": "字" * 10, "request_key": "minimum"}
        )
        maximum = service.create_report(
            **{**REPORT, "title": "字" * 50, "description": "字" * 1000, "request_key": "x" * 64}
        )
        assert minimum["data"]["id"] != maximum["data"]["id"]


@pytest.mark.parametrize("size", [0, 51, True, "20"])
def test_query_rejects_invalid_size(configured, size):
    with configured.app_context():
        with pytest.raises(TicketError):
            TicketQueryService(actor(1)).list_tickets("mine", size=size)


def test_history_visibility_and_status_filters(configured, ticket_id):
    with configured.app_context():
        before = TicketQueryService(actor(2)).get_ticket(ticket_id)
        assert "history" not in before
        student, worker = TicketService(actor(1)), TicketService(actor(2))
        worker.claim_ticket(ticket_id, 0)
        worker.submit_completion(ticket_id, 1, "已修复")
        student.confirm_ticket(ticket_id, 2)
        for account_id in (1, 2, 3):
            detail = TicketQueryService(actor(account_id)).get_ticket(ticket_id)
            assert [event["action"] for event in detail["history"]] == [
                "CREATE",
                "CLAIM",
                "COMPLETE",
                "CONFIRM",
            ]
            assert [event["actor_name"] for event in detail["history"]] == [
                "张同学",
                "李师傅",
                "李师傅",
                "张同学",
            ]
        query = TicketQueryService(actor(1))
        assert query.list_tickets("mine", status="COMPLETED", ticket_id=ticket_id)["total"] == 1
        assert query.list_tickets("mine", status="OPEN")["total"] == 0
        assert TicketQueryService(actor(4)).list_tickets("mine", ticket_id=ticket_id)["total"] == 0
        with pytest.raises(TicketError):
            query.list_tickets("mine", status="invalid")


def test_filter_html_and_query_validation(configured, ticket_id, client, submit):
    login(submit)
    body = client.get(f"/tickets?status=OPEN&ticket_id={ticket_id}&size=1").get_data(as_text=True)
    assert "水龙头漏水" in body
    assert "处理历史" in client.get(f"/tickets/{ticket_id}").get_data(as_text=True)
    for query in [
        "size=51",
        "size=bad",
        "status=HACK",
        "ticket_id=-1",
        "ticket_id=99999999999999999999999",
    ]:
        assert client.get(f"/tickets?{query}").status_code == 400
    login(submit, "worker001", "Worker@123")
    assert "处理历史" not in client.get(f"/tickets/{ticket_id}").get_data(as_text=True)
    assert "张同学" not in client.get(f"/tickets/{ticket_id}").get_data(as_text=True)
