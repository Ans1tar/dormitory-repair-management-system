from pathlib import Path

import pytest

from app import create_app


@pytest.fixture()
def app(tmp_path: Path):
    return create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE": tmp_path / "test.sqlite3",
        }
    )


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def submit(client):
    """Submit a form with this client's real session CSRF token."""

    def post(path, data=None, **kwargs):
        client.get("/login")
        with client.session_transaction() as state:
            token = state["csrf_token"]
        return client.post(path, data={**(data or {}), "csrf_token": token}, **kwargs)

    return post


@pytest.fixture()
def admin(submit):
    submit("/login", data={"login_name": "admin001", "password": "Admin@123"})
    return submit
