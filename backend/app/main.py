"""应用装配入口。"""

from __future__ import annotations

from fastapi import FastAPI

from .agent import MessageFactory, build_model_factory
from .auth import ApiAuthMiddleware, AuthService, create_auth_router
from .config import Settings
from .events import EventLog
from .games import GameStore, create_games_router
from .preview import create_preview_router
from .runs import DEFAULT_RUN_TIMEOUT_SECONDS, RunManager, ToolsFactory, create_runs_router


def create_app(
    settings: Settings | None = None,
    *,
    model_factory: MessageFactory | None = None,
    tools_factory: ToolsFactory | None = None,
    run_timeout_seconds: float = DEFAULT_RUN_TIMEOUT_SECONDS,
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
    runs = RunManager(
        store,
        events,
        factory,
        run_timeout_seconds=run_timeout_seconds,
        context_window_tokens=settings.context_window_tokens,
        tools_factory=tools_factory,
    )
    # 启动时收尾上次进程被杀时停在半途的 run：补失败终态并清理未配对工具调用。
    runs.recover_interrupted_runs()
    app.state.games = store
    app.state.events = events
    app.state.runs = runs

    app.add_middleware(ApiAuthMiddleware, auth=auth)
    app.include_router(create_auth_router(auth))
    app.include_router(create_games_router(store, is_running=runs.is_running))
    app.include_router(create_runs_router(store, runs, events))
    app.include_router(create_preview_router(store))
    return app
