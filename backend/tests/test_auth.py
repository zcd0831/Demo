"""口令登录与访问控制在 HTTP API seam 上的行为。"""

from __future__ import annotations

import time
from http.cookies import Morsel, SimpleCookie
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

SESSION_COOKIE_NAME = "game_agent_session"
# 7 天，单位秒。
SESSION_MAX_AGE = 7 * 24 * 60 * 60


def session_cookie(response) -> Morsel:
    raw = response.headers.get("set-cookie")
    assert raw is not None, "登录响应应下发会话 cookie"
    jar = SimpleCookie()
    jar.load(raw)
    assert SESSION_COOKIE_NAME in jar
    return jar[SESSION_COOKIE_NAME]


def test_auth_status_is_public_and_reports_logged_out(client: TestClient) -> None:
    response = client.get("/api/auth/status")

    assert response.status_code == 200
    assert response.json() == {"authenticated": False}


def test_wrong_password_returns_401_without_session(
    client: TestClient, password: str
) -> None:
    response = client.post("/api/auth/login", json={"password": password + "-wrong"})

    assert response.status_code == 401
    assert "set-cookie" not in response.headers
    assert client.get("/api/auth/status").json() == {"authenticated": False}


def test_correct_password_logs_in_for_seven_days(
    client: TestClient, password: str
) -> None:
    response = client.post("/api/auth/login", json={"password": password})

    assert response.status_code == 204
    cookie = session_cookie(response)
    assert cookie.value
    assert cookie["httponly"] is True
    assert cookie["samesite"].lower() == "lax"
    assert cookie["path"] == "/"
    assert int(cookie["max-age"]) == SESSION_MAX_AGE
    assert cookie["secure"] == ""


def test_status_reports_authenticated_after_login(
    client: TestClient, password: str
) -> None:
    assert client.post("/api/auth/login", json={"password": password}).status_code == 204

    response = client.get("/api/auth/status")

    assert response.status_code == 200
    assert response.json() == {"authenticated": True}


def test_protected_api_rejects_anonymous_requests(client: TestClient) -> None:
    for method, path in [
        ("GET", "/api/games"),
        ("POST", "/api/games"),
        ("GET", "/api/games/unknown-game"),
        ("GET", "/api/games/unknown-game/events"),
        ("GET", "/api/games/unknown-game/stream"),
        ("POST", "/api/games/unknown-game/messages"),
        ("GET", "/api/does-not-exist"),
    ]:
        response = client.request(method, path)

        assert response.status_code == 401, f"{method} {path} 应要求登录"


def test_protected_api_accepts_authenticated_requests(
    client: TestClient, password: str
) -> None:
    assert client.post("/api/auth/login", json={"password": password}).status_code == 204

    # 已登录时鉴权门放行到路由层：不存在的 API 返回 404 而不是 401。
    response = client.get("/api/does-not-exist")

    assert response.status_code == 404


def test_logout_invalidates_the_session_on_the_server(
    client: TestClient, password: str
) -> None:
    login_response = client.post("/api/auth/login", json={"password": password})
    token = client.cookies.get(SESSION_COOKIE_NAME)
    assert token

    logout_response = client.post("/api/auth/logout")

    assert logout_response.status_code == 204
    assert client.get("/api/auth/status").json() == {"authenticated": False}
    # 即使客户端仍持有旧 cookie，服务端也已注销该会话。
    stale = client.get(
        "/api/auth/status",
        headers={"Cookie": f"{SESSION_COOKIE_NAME}={token}"},
    )
    assert stale.json() == {"authenticated": False}
    assert (
        client.get(
            "/api/games",
            headers={"Cookie": f"{SESSION_COOKIE_NAME}={token}"},
        ).status_code
        == 401
    )


def test_logout_requires_a_session(client: TestClient) -> None:
    assert client.post("/api/auth/logout").status_code == 401


def test_session_expires_after_ttl(make_client, password: str) -> None:
    with make_client(session_ttl_seconds=1) as client:
        login_response = client.post("/api/auth/login", json={"password": password})
        assert login_response.status_code == 204
        assert int(session_cookie(login_response)["max-age"]) == 1
        token = client.cookies.get(SESSION_COOKIE_NAME)
        client.cookies.clear()

        time.sleep(1.1)

        stale_header = {"Cookie": f"{SESSION_COOKIE_NAME}={token}"}
        assert client.get("/api/auth/status", headers=stale_header).json() == {
            "authenticated": False
        }
        assert client.get("/api/games", headers=stale_header).status_code == 401


def test_secure_cookie_when_https_is_configured(make_client, password: str) -> None:
    with make_client(cookie_secure=True) as client:
        response = client.post("/api/auth/login", json={"password": password})

        assert response.status_code == 204
        assert session_cookie(response)["secure"] is True


def test_secure_cookie_is_configured_through_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, password: str
) -> None:
    monkeypatch.setenv("GAME_AGENT_DATA_DIR", str(tmp_path / "env-data"))
    monkeypatch.setenv("APP_PASSWORD", password)
    monkeypatch.setenv("GAME_AGENT_COOKIE_SECURE", "true")
    # 这个测试只验证 cookie 的 Secure 开关；模型配置不在此处验证。
    monkeypatch.setenv("LLM_MODE", "fake")

    with TestClient(create_app(Settings.from_env())) as client:
        response = client.post("/api/auth/login", json={"password": password})

        assert response.status_code == 204
        assert session_cookie(response)["secure"] is True
