"""HTTP API seam 测试夹具：临时数据目录 + 固定口令 + 进程内 ASGI 应用。"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

TEST_PASSWORD = "test-password-2f8c"


@pytest.fixture
def password() -> str:
    return TEST_PASSWORD


@pytest.fixture
def make_client(tmp_path: Path) -> Callable[..., Any]:
    """按需构造应用；overrides 覆盖 Settings 字段（如 session_ttl_seconds）。"""

    @contextmanager
    def _make_client(
        model_factory: Any = None,
        *,
        tools_factory: Any = None,
        run_timeout_seconds: float | None = None,
        **overrides: Any,
    ) -> Iterator[TestClient]:
        params: dict[str, Any] = {
            "data_dir": tmp_path / "data",
            "app_password": TEST_PASSWORD,
            # 测试默认用脚本化假模型，避免依赖真实 OpenAI 配置。
            "llm_mode": "fake",
        }
        params.update(overrides)
        app_kwargs: dict[str, Any] = {"model_factory": model_factory}
        if tools_factory is not None:
            app_kwargs["tools_factory"] = tools_factory
        if run_timeout_seconds is not None:
            app_kwargs["run_timeout_seconds"] = run_timeout_seconds
        with TestClient(create_app(Settings(**params), **app_kwargs)) as client:
            yield client

    return _make_client


@pytest.fixture
def client(make_client: Callable[..., Any]) -> Iterator[TestClient]:
    with make_client() as test_client:
        yield test_client
