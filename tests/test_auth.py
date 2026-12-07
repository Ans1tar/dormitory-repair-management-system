def test_login_page_is_available(client):
    response = client.get("/login")
    assert response.status_code == 200
    assert "宿舍报修管理系统：云园申" in response.get_data(as_text=True)


def test_valid_login_reaches_role_dashboard(client, submit):
    response = submit(
        "/login",
        data={"login_name": "student001", "password": "Student@123"},
        follow_redirects=True,
    )
    body = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "当前登录身份：学生" in body
    assert "工作台" in body


def test_invalid_login_is_rejected(client, submit):
    response = submit(
        "/login",
        data={"login_name": "student001", "password": "wrong"},
    )
    assert response.status_code == 200
    assert "账号或密码不正确" in response.get_data(as_text=True)


def test_dashboard_requires_login(client):
    response = client.get("/dashboard")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


def test_logout_clears_session(client, submit):
    submit(
        "/login",
        data={"login_name": "worker001", "password": "Worker@123"},
    )
    response = submit("/logout", follow_redirects=True)
    assert response.status_code == 200
    assert "你已安全退出" in response.get_data(as_text=True)
