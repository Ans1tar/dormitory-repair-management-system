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


def test_login_page_is_available(client):
    response = client.get("/login")
    assert response.status_code == 200
    assert "宿舍报修管理系统：云园申" in response.get_data(as_text=True)


def test_valid_login_reaches_role_dashboard(client):
    response = client.post(
        "/login",
        data={"login_name": "student001", "password": "Student@123"},
        follow_redirects=True,
    )
    body = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "当前登录身份：学生" in body
    assert "工作台" in body


def test_invalid_login_is_rejected(client):
    response = client.post(
        "/login",
        data={"login_name": "student001", "password": "wrong"},
    )
    assert response.status_code == 200
    assert "账号或密码不正确" in response.get_data(as_text=True)


def test_dashboard_requires_login(client):
    response = client.get("/dashboard")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


def test_logout_clears_session(client):
    client.post(
        "/login",
        data={"login_name": "worker001", "password": "Worker@123"},
    )
    response = client.post("/logout", follow_redirects=True)
    assert response.status_code == 200
    assert "你已安全退出" in response.get_data(as_text=True)
