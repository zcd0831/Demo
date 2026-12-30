"""应用装配入口。"""

from __future__ import annotations

from fastapi import FastAPI

from .agent import MessageFactory, build_model_factory
from .auth import ApiAuthMiddleware, AuthService, create_auth_router
from .config import Settings
from .events import EventLog
from .games import GameStore, create_games_router
from .preview import create_preview_router
from .runs import RunManager, create_runs_router


def create_app(
    settings: Settings | None = None,
    *,
    model_factory: MessageFactory | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    factory = model_factory or build_model_factory(settings)

    app = FastAPI(title="小游戏工坊 / Game Agent")
    auth = AuthService(settings)
    app.state.settings = settings
    app.state.auth = auth

    store = GameStore(settings.data_dir)
    events = EventLog(settings.data_dir / "games")
    runs = RunManager(store, events, factory)
    app.state.games = store
    app.state.events = events
    app.state.runs = runs

    app.add_middleware(ApiAuthMiddleware, auth=auth)
    app.include_router(create_auth_router(auth))
    app.include_router(create_games_router(store, is_running=runs.is_running))
    app.include_router(create_runs_router(store, runs, events))
    app.include_router(create_preview_router(store))
    return app
