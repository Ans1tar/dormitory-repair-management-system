"""Repeatable local query smoke benchmark; never opens the user's database."""

import json
import statistics
import sys
import tempfile
from pathlib import Path
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import create_app
from app.db import get_db
from app.ticket_service import TicketService


def main():
    with tempfile.TemporaryDirectory() as folder:
        app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "benchmark-only",
                "DATABASE": Path(folder) / "benchmark.sqlite3",
            }
        )
        with app.app_context():
            database = get_db()
            database.execute("INSERT INTO dorm_room (building_code, room_no) VALUES ('A','101')")
            database.execute("INSERT INTO fault_category(name) VALUES ('水电')")
            database.execute("UPDATE app_user SET room_id=1 WHERE id=1")
            database.commit()
            student = database.execute("SELECT * FROM app_user WHERE id=1").fetchone()
            service = TicketService(student)
            writes = []
            for index in range(1000):
                start = perf_counter()
                service.create_report(
                    "水龙头漏水",
                    1,
                    "洗手台水龙头关闭后仍漏水需要维修",
                    "13800000000",
                    f"benchmark-{index}",
                )
                writes.append((perf_counter() - start) * 1000)
        client = app.test_client()
        client.get("/login")
        with client.session_transaction() as state:
            token = state["csrf_token"]
        response = client.post(
            "/login",
            data={"login_name": "student001", "password": "Student@123", "csrf_token": token},
        )
        assert response.status_code == 302
        times = []
        for index in range(100):
            start = perf_counter()
            response = client.get(f"/tickets?status=OPEN&page={(index % 50) + 1}&size=20")
            assert response.status_code == 200
            times.append((perf_counter() - start) * 1000)
        result = {
            "environment": "local Flask test client, temporary SQLite, sequential requests",
            "tickets": 1000,
            "read_requests": 100,
            "query_median_ms": round(statistics.median(times), 2),
            "query_p95_ms": round(sorted(times)[94], 2),
            "create_p95_ms": round(sorted(writes)[949], 2),
            "smoke_target_query_p95_ms": 500,
            "passed": sorted(times)[94] < 500,
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if not result["passed"]:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
