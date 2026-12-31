"""启动失败行为：必需环境变量缺失时后端必须拒绝启动并说明缺什么。

这些测试通过真实进程启动入口（`python -m app`），因为“启动失败”是进程级行为，
不是某个 HTTP 端点能观察到的。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]

# 测试进程不能继承开发者本机的配置，否则“缺失”场景会被真实值掩盖。
CONFIG_ENV_VARS = (
    "GAME_AGENT_DATA_DIR",
    "APP_PASSWORD",
    "GAME_AGENT_COOKIE_SECURE",
    "GAME_AGENT_SESSION_TTL_SECONDS",
    "GAME_AGENT_CONTEXT_WINDOW_TOKENS",
    "LLM_MODE",
    "OPENAI_BASE_URL",
    "OPENAI_API_KEY",
    "OPENAI_MODEL",
    "OPENAI_TEMPERATURE",
    "OPENAI_MAX_TOKENS",
    "GAME_AGENT_MAX_READ_CHARS",
    "GAME_AGENT_MAX_TOOL_CALLS_PER_RUN",
    "GAME_AGENT_RUN_TIMEOUT_SECONDS",
)


def start_backend(
    env_updates: dict[str, str], *args: str
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    for name in CONFIG_ENV_VARS:
        env.pop(name, None)
    env.update(env_updates)
    return subprocess.run(
        [sys.executable, "-m", "app", *args],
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


def test_default_openai_mode_fails_without_model_configuration(tmp_path: Path) -> None:
    # 不设置 LLM_MODE 时默认是 openai；缺少模型三要素必须启动失败并逐项点名。
    result = start_backend(
        {
            "GAME_AGENT_DATA_DIR": str(tmp_path / "data"),
            "APP_PASSWORD": "correct horse battery staple",
        },
        "--check",
    )

    assert result.returncode != 0
    assert "启动失败" in result.stderr
    for name in ("OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL"):
        assert name in result.stderr


def test_fake_mode_provides_a_startup_without_any_openai_configuration(
    tmp_path: Path,
) -> None:
    result = start_backend(
        {
            "GAME_AGENT_DATA_DIR": str(tmp_path / "data"),
            "APP_PASSWORD": "correct horse battery staple",
            "LLM_MODE": "fake",
        },
        "--check",
    )

    assert result.returncode == 0, result.stderr
    assert "配置检查通过" in result.stdout


def test_openai_mode_passes_startup_check_with_model_configuration(
    tmp_path: Path,
) -> None:
    result = start_backend(
        {
            "GAME_AGENT_DATA_DIR": str(tmp_path / "data"),
            "APP_PASSWORD": "correct horse battery staple",
            "OPENAI_BASE_URL": "https://llm.example.invalid/v1",
            "OPENAI_API_KEY": "sk-test-not-a-real-key",
            "OPENAI_MODEL": "example-model",
        },
        "--check",
    )

    assert result.returncode == 0, result.stderr
    assert "配置检查通过" in result.stdout


def test_data_dir_inside_repository_fails_startup() -> None:
    # 数据目录落在仓库内会污染版本库；启动校验必须拒绝且不创建目录。
    target = BACKEND_DIR / "tests" / "data-inside-repo-must-not-be-created"
    assert not target.exists()
    result = start_backend(
        {
            "GAME_AGENT_DATA_DIR": str(target),
            "APP_PASSWORD": "correct horse battery staple",
            "LLM_MODE": "fake",
        },
        "--check",
    )

    assert result.returncode != 0
    assert "启动失败" in result.stderr
    assert "GAME_AGENT_DATA_DIR" in result.stderr
    assert "仓库" in result.stderr
    assert not target.exists()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("OPENAI_TEMPERATURE", "not-a-number"),
        ("OPENAI_MAX_TOKENS", "0"),
        ("OPENAI_MAX_TOKENS", "many"),
    ],
)
def test_invalid_openai_numeric_config_fails_startup(
    tmp_path: Path, name: str, value: str
) -> None:
    result = start_backend(
        {
            "GAME_AGENT_DATA_DIR": str(tmp_path / "data"),
            "APP_PASSWORD": "correct horse battery staple",
            "LLM_MODE": "fake",
            name: value,
        },
        "--check",
    )

    assert result.returncode != 0
    assert "启动失败" in result.stderr
    assert name in result.stderr


@pytest.mark.parametrize("value", ["0", "-5", "many", "1.5"])
def test_invalid_context_window_fails_startup(tmp_path: Path, value: str) -> None:
    result = start_backend(
        {
            "GAME_AGENT_DATA_DIR": str(tmp_path / "data"),
            "APP_PASSWORD": "correct horse battery staple",
            "LLM_MODE": "fake",
            "GAME_AGENT_CONTEXT_WINDOW_TOKENS": value,
        },
        "--check",
    )

    assert result.returncode != 0
    assert "启动失败" in result.stderr
    assert "GAME_AGENT_CONTEXT_WINDOW_TOKENS" in result.stderr


def test_valid_context_window_passes_startup_check(tmp_path: Path) -> None:
    result = start_backend(
        {
            "GAME_AGENT_DATA_DIR": str(tmp_path / "data"),
            "APP_PASSWORD": "correct horse battery staple",
            "LLM_MODE": "fake",
            "GAME_AGENT_CONTEXT_WINDOW_TOKENS": "64000",
        },
        "--check",
    )

    assert result.returncode == 0, result.stderr
    assert "配置检查通过" in result.stdout


def test_repository_root_itself_fails_as_data_dir() -> None:
    result = start_backend(
        {
            "GAME_AGENT_DATA_DIR": str(BACKEND_DIR.parent),
            "APP_PASSWORD": "correct horse battery staple",
            "LLM_MODE": "fake",
        },
        "--check",
    )

    assert result.returncode != 0
    assert "启动失败" in result.stderr
    assert "GAME_AGENT_DATA_DIR" in result.stderr
    assert "仓库" in result.stderr


def test_run_limit_defaults_are_reported_by_startup_check(tmp_path: Path) -> None:
    result = start_backend(
        {
            "GAME_AGENT_DATA_DIR": str(tmp_path / "data"),
            "APP_PASSWORD": "correct horse battery staple",
            "LLM_MODE": "fake",
        },
        "--check",
    )

    assert result.returncode == 0, result.stderr
    assert "配置检查通过。" in result.stdout
    assert "单次读取字符数=100000" in result.stdout
    assert "每轮工具调用上限=100" in result.stdout
    assert "每轮超时秒数=600" in result.stdout


def test_run_limit_overrides_are_reported_by_startup_check(tmp_path: Path) -> None:
    result = start_backend(
        {
            "GAME_AGENT_DATA_DIR": str(tmp_path / "data"),
            "APP_PASSWORD": "correct horse battery staple",
            "LLM_MODE": "fake",
            "GAME_AGENT_MAX_READ_CHARS": "1234",
            "GAME_AGENT_MAX_TOOL_CALLS_PER_RUN": "7",
            "GAME_AGENT_RUN_TIMEOUT_SECONDS": "45",
        },
        "--check",
    )

    assert result.returncode == 0, result.stderr
    assert "配置检查通过。" in result.stdout
    assert "单次读取字符数=1234" in result.stdout
    assert "每轮工具调用上限=7" in result.stdout
    assert "每轮超时秒数=45" in result.stdout


def test_run_limit_env_vars_are_accepted_by_startup_check(tmp_path: Path) -> None:
    result = start_backend(
        {
            "GAME_AGENT_DATA_DIR": str(tmp_path / "data"),
            "APP_PASSWORD": "correct horse battery staple",
            "LLM_MODE": "fake",
            "GAME_AGENT_MAX_READ_CHARS": "1234",
            "GAME_AGENT_MAX_TOOL_CALLS_PER_RUN": "7",
            "GAME_AGENT_RUN_TIMEOUT_SECONDS": "45",
        },
        "--check",
    )

    assert result.returncode == 0, result.stderr
    assert "配置检查通过" in result.stdout


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("GAME_AGENT_MAX_READ_CHARS", "0"),
        ("GAME_AGENT_MAX_READ_CHARS", "many"),
        ("GAME_AGENT_MAX_TOOL_CALLS_PER_RUN", "0"),
        ("GAME_AGENT_MAX_TOOL_CALLS_PER_RUN", "-3"),
        ("GAME_AGENT_RUN_TIMEOUT_SECONDS", "0"),
        ("GAME_AGENT_RUN_TIMEOUT_SECONDS", "1.5"),
    ],
)
def test_invalid_run_limit_config_fails_startup(
    tmp_path: Path, name: str, value: str
) -> None:
    result = start_backend(
        {
            "GAME_AGENT_DATA_DIR": str(tmp_path / "data"),
            "APP_PASSWORD": "correct horse battery staple",
            "LLM_MODE": "fake",
            name: value,
        },
        "--check",
    )

    assert result.returncode != 0
    assert "启动失败" in result.stderr
    assert name in result.stderr
