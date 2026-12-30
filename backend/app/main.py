"""应用装配入口。"""

from __future__ import annotations

from fastapi import FastAPI

from .auth import ApiAuthMiddleware, AuthService, create_auth_router
from .config import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    settings.data_dir.mkdir(parents=True, exist_ok=True)

    app = FastAPI(title="小游戏工坊 / Game Agent")
    auth = AuthService(settings)
    app.state.settings = settings
    app.state.auth = auth

    app.add_middleware(ApiAuthMiddleware, auth=auth)
    app.include_router(create_auth_router(auth))
    return app
