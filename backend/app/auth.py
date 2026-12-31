"""单用户口令认证、会话与 /api 访问控制。"""

from __future__ import annotations

import hmac
import secrets
import threading
import time

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel
from starlette.requests import Request as StarletteRequest
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .config import Settings

SESSION_COOKIE_NAME = "game_agent_session"

# 允许匿名访问的 API（方法 + 路径）；其余 /api/* 都需要有效会话。
PUBLIC_API_ROUTES = frozenset(
    {
        ("POST", "/api/auth/login"),
        ("GET", "/api/auth/status"),
    }
)


class SessionStore:
    """内存会话表：token -> 过期时刻（monotonic）。进程重启即清空。"""

    def __init__(self, ttl_seconds: int) -> None:
        self._ttl_seconds = ttl_seconds
        self._expires_at: dict[str, float] = {}
        self._lock = threading.Lock()

    def create(self) -> str:
        token = secrets.token_urlsafe(32)
        now = time.monotonic()
        with self._lock:
            # 顺手清掉过期会话，避免长期运行时内存增长。
            for stale in [key for key, expiry in self._expires_at.items() if expiry <= now]:
                self._expires_at.pop(stale, None)
            self._expires_at[token] = now + self._ttl_seconds
        return token

    def is_valid(self, token: str | None) -> bool:
        if not token:
            return False
        now = time.monotonic()
        with self._lock:
            expiry = self._expires_at.get(token)
            if expiry is None:
                return False
            if expiry <= now:
                self._expires_at.pop(token, None)
                return False
            return True

    def revoke(self, token: str | None) -> None:
        if not token:
            return
        with self._lock:
            self._expires_at.pop(token, None)


class AuthService:
    """口令校验与 cookie 读写策略。"""

    def __init__(self, settings: Settings) -> None:
        self._password = settings.app_password.encode("utf-8")
        self._session_ttl_seconds = settings.session_ttl_seconds
        self._force_secure_cookie = settings.cookie_secure
        self._sessions = SessionStore(settings.session_ttl_seconds)

    def login(self, password: str) -> str | None:
        if not hmac.compare_digest(password.encode("utf-8"), self._password):
            return None
        return self._sessions.create()

    def is_authenticated(self, token: str | None) -> bool:
        return self._sessions.is_valid(token)

    def logout(self, token: str | None) -> None:
        self._sessions.revoke(token)

    def set_session_cookie(self, response: Response, token: str, request: Request) -> None:
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            max_age=self._session_ttl_seconds,
            httponly=True,
            samesite="lax",
            secure=self._use_secure_cookie(request),
            path="/",
        )

    def clear_session_cookie(self, response: Response, request: Request) -> None:
        response.delete_cookie(
            key=SESSION_COOKIE_NAME,
            path="/",
            secure=self._use_secure_cookie(request),
            httponly=True,
            samesite="lax",
        )

    def _use_secure_cookie(self, request: Request) -> bool:
        # 显式配置优先；直接通过 HTTPS 访问时也自动带 Secure。
        return self._force_secure_cookie or request.url.scheme == "https"


class LoginPayload(BaseModel):
    password: str


def create_auth_router(auth: AuthService) -> APIRouter:
    router = APIRouter(prefix="/api/auth", tags=["auth"])

    @router.post("/login", status_code=204)
    def login(payload: LoginPayload, request: Request) -> Response:
        token = auth.login(payload.password)
        if token is None:
            raise HTTPException(status_code=401, detail="口令不正确")
        response = Response(status_code=204)
        auth.set_session_cookie(response, token, request)
        return response

    @router.post("/logout", status_code=204)
    def logout(request: Request) -> Response:
        auth.logout(request.cookies.get(SESSION_COOKIE_NAME))
        response = Response(status_code=204)
        auth.clear_session_cookie(response, request)
        return response

    @router.get("/status")
    def status(request: Request) -> dict[str, bool]:
        return {"authenticated": auth.is_authenticated(request.cookies.get(SESSION_COOKIE_NAME))}

    return router


def is_protected_api(path: str, method: str) -> bool:
    if path != "/api" and not path.startswith("/api/"):
        return False
    return (method.upper(), path) not in PUBLIC_API_ROUTES


class ApiAuthMiddleware:
    """纯 ASGI 中间件：未登录时在路由前拦下 /api/*，并保持流式响应不被缓冲。"""

    def __init__(self, app: ASGIApp, auth: AuthService) -> None:
        self.app = app
        self.auth = auth

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and is_protected_api(scope["path"], scope["method"]):
            request = StarletteRequest(scope)
            token = request.cookies.get(SESSION_COOKIE_NAME)
            if not self.auth.is_authenticated(token):
                response = JSONResponse({"detail": "未登录"}, status_code=401)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
