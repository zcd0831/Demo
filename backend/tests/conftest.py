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
    def _make_client(model_factory: Any = None, **overrides: Any) -> Iterator[TestClient]:
        params: dict[str, Any] = {
            "data_dir": tmp_path / "data",
            "app_password": TEST_PASSWORD,
        }
        params.update(overrides)
        with TestClient(
            create_app(Settings(**params), model_factory=model_factory)
        ) as client:
            yield client

    return _make_client


@pytest.fixture
def client(make_client: Callable[..., Any]) -> Iterator[TestClient]:
    with make_client() as test_client:
        yield test_client
