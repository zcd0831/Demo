"""应用装配入口。"""

from __future__ import annotations

from fastapi import FastAPI

from .auth import ApiAuthMiddleware, AuthService, create_auth_router
from .config import Settings
from .games import GameStore, create_games_router


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    settings.data_dir.mkdir(parents=True, exist_ok=True)

    app = FastAPI(title="小游戏工坊 / Game Agent")
    auth = AuthService(settings)
    app.state.settings = settings
    app.state.auth = auth

    store = GameStore(settings.data_dir)
    app.state.games = store

    app.add_middleware(ApiAuthMiddleware, auth=auth)
    app.include_router(create_auth_router(auth))
    app.include_router(create_games_router(store))
    return app
