"""启动失败行为：必需环境变量缺失时后端必须拒绝启动并说明缺什么。

这些测试通过真实进程启动入口（`python -m app`），因为“启动失败”是进程级行为，
不是某个 HTTP 端点能观察到的。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]

AUTH_ENV_VARS = (
    "GAME_AGENT_DATA_DIR",
    "APP_PASSWORD",
    "GAME_AGENT_COOKIE_SECURE",
    "GAME_AGENT_SESSION_TTL_SECONDS",
)


def start_backend(env_updates: dict[str, str]) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    for name in AUTH_ENV_VARS:
        env.pop(name, None)
    env.update(env_updates)
    return subprocess.run(
        [sys.executable, "-m", "app"],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )


def test_missing_data_dir_fails_startup_and_names_the_variable() -> None:
    result = start_backend({"APP_PASSWORD": "correct horse battery staple"})

    assert result.returncode != 0
    assert "启动失败" in result.stderr
    assert "GAME_AGENT_DATA_DIR" in result.stderr


def test_missing_password_fails_startup_and_names_the_variable(tmp_path: Path) -> None:
    result = start_backend({"GAME_AGENT_DATA_DIR": str(tmp_path / "data")})

    assert result.returncode != 0
    assert "启动失败" in result.stderr
    assert "APP_PASSWORD" in result.stderr


def test_all_missing_variables_are_listed() -> None:
    result = start_backend({})

    assert result.returncode != 0
    assert "GAME_AGENT_DATA_DIR" in result.stderr
    assert "APP_PASSWORD" in result.stderr


def test_blank_values_count_as_missing() -> None:
    result = start_backend({"GAME_AGENT_DATA_DIR": "   ", "APP_PASSWORD": "   "})

    assert result.returncode != 0
    assert "GAME_AGENT_DATA_DIR" in result.stderr
    assert "APP_PASSWORD" in result.stderr
