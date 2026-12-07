import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from test_tickets import actor
from test_tickets import configured as configured
from test_tickets import ticket_id as ticket_id

from app import create_app
from app.db import get_db
from app.maintenance import backup_database, database_lock, inspect_database, restore_database
from app.ticket_service import TicketService


def test_backup_restore_preserves_business_state_and_revokes_sessions(
    configured, ticket_id, tmp_path, submit
):
    with configured.app_context():
        TicketService(actor(2)).claim_ticket(ticket_id, 0)
        TicketService(actor(2)).submit_completion(ticket_id, 1, "已维修")
    submit("/login", data={"login_name": "student001", "password": "Student@123"})
    database = Path(configured.config["DATABASE"])
    expected = inspect_database(database)
    backup = backup_database(database, tmp_path / "snapshot.sqlite3")
    with configured.app_context():
        get_db().execute(
            "INSERT INTO audit_log (actor_id, action, object_type, object_id, result, occurred_at) VALUES (3, 'ROOM_SAVE', 'room', 1, 'OK', '2026-01-01T00:00:00+00:00')"
        )
        get_db().commit()
    expected = inspect_database(database)
    backup = backup_database(database, tmp_path / "snapshot-with-audit.sqlite3")
    with configured.app_context():
        TicketService(actor(1)).confirm_ticket(ticket_id, 2)
    result = restore_database(backup, database)
    assert inspect_database(database) == expected
    assert Path(result["recovery_copy"]).is_file()
    assert inspect_database(Path(result["recovery_copy"]))["tickets"][0][3] == "COMPLETED"
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM auth_session").fetchone()[0] == 0


def test_invalid_backup_never_changes_destination(configured, ticket_id, tmp_path):
    database = Path(configured.config["DATABASE"])
    before = database.read_bytes()
    invalid = tmp_path / "corrupt.sqlite3"
    invalid.write_bytes(b"not a database")
    with pytest.raises(sqlite3.DatabaseError):
        restore_database(invalid, database)
    assert database.read_bytes() == before


def test_backup_never_overwrites_existing_file(configured, ticket_id, tmp_path):
    database = Path(configured.config["DATABASE"])
    destination = tmp_path / "existing.sqlite3"
    destination.write_bytes(b"existing contents")
    with pytest.raises(ValueError):
        backup_database(database, destination)
    assert destination.read_bytes() == b"existing contents"
    with pytest.raises(ValueError):
        backup_database(database, database)


def test_running_server_lock_blocks_restore(configured, ticket_id, tmp_path):
    database = Path(configured.config["DATABASE"])
    backup = backup_database(database, tmp_path / "copy.sqlite3")
    with database_lock(database):
        with pytest.raises(RuntimeError):
            restore_database(backup, database)
    assert inspect_database(database) == inspect_database(backup)


def test_restore_can_recover_damaged_target(configured, ticket_id, tmp_path):
    source = Path(configured.config["DATABASE"])
    target = tmp_path / "damaged.sqlite3"
    target.write_bytes(b"damaged original")
    result = restore_database(source, target)
    assert Path(result["recovery_copy"]).read_bytes() == b"damaged original"
    assert inspect_database(source) == inspect_database(target)


def test_inconsistent_backup_is_rejected(configured, ticket_id):
    database = Path(configured.config["DATABASE"])
    with configured.app_context():
        connection = get_db()
        connection.execute(
            "UPDATE repair_ticket SET status='COMPLETED', worker_id=2, claimed_at=created_at"
        )
        connection.commit()
    with pytest.raises(ValueError, match="不一致"):
        inspect_database(database)


def test_restart_preserves_completed_ticket(configured, ticket_id):
    with configured.app_context():
        TicketService(actor(2)).claim_ticket(ticket_id, 0)
        TicketService(actor(2)).submit_completion(ticket_id, 1, "已修复")
        TicketService(actor(1)).confirm_ticket(ticket_id, 2)
    restarted = create_app(dict(configured.config))
    with restarted.app_context():
        row = (
            get_db()
            .execute("SELECT status, version FROM repair_ticket WHERE id=?", (ticket_id,))
            .fetchone()
        )
        assert tuple(row) == ("COMPLETED", 3)
        assert (
            get_db()
            .execute("SELECT COUNT(*) FROM ticket_event WHERE ticket_id=?", (ticket_id,))
            .fetchone()[0]
            == 4
        )
