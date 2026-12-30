"""环境变量配置。

配置只能在进程启动时从环境读取；缺少必需项时抛出 ConfigError，
由启动入口转成可读的中文错误并以非零状态退出。
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

# 7 天会话有效期（秒）。
DEFAULT_SESSION_TTL_SECONDS = 7 * 24 * 60 * 60

# 显式设置、缺失即启动失败的环境变量。
REQUIRED_ENV_VARS = ("GAME_AGENT_DATA_DIR", "APP_PASSWORD")

# 本阶段默认 fake；真实模型接入在后续 ticket 中实现。
DEFAULT_LLM_MODE = "fake"
VALID_LLM_MODES = frozenset({"fake", "openai"})


class ConfigError(RuntimeError):
    """配置缺失或取值非法。"""


@dataclass(frozen=True, slots=True)
class Settings:
    """一次应用启动所需的全部配置。"""

    data_dir: Path
    app_password: str
    cookie_secure: bool = False
    session_ttl_seconds: int = DEFAULT_SESSION_TTL_SECONDS
    llm_mode: str = DEFAULT_LLM_MODE

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        values = os.environ if env is None else env

        missing = [name for name in REQUIRED_ENV_VARS if not (values.get(name) or "").strip()]
        if missing:
            names = "、".join(missing)
            raise ConfigError(f"缺少必需的环境变量：{names}。请参考 .env.example 配置后重试。")

        return cls(
            data_dir=Path(values["GAME_AGENT_DATA_DIR"]).expanduser(),
            app_password=values["APP_PASSWORD"],
            cookie_secure=_read_bool(values, "GAME_AGENT_COOKIE_SECURE"),
            session_ttl_seconds=_read_ttl(values),
            llm_mode=_read_llm_mode(values),
        )


def _read_bool(values: Mapping[str, str], name: str) -> bool:
    raw = (values.get(name) or "").strip().lower()
    if not raw:
        return False
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"{name} 必须是 true 或 false，当前值为 {raw!r}。")


def _read_llm_mode(values: Mapping[str, str]) -> str:
    raw = (values.get("LLM_MODE") or DEFAULT_LLM_MODE).strip().lower()
    if raw not in VALID_LLM_MODES:
        raise ConfigError("LLM_MODE 必须是 fake 或 openai。")
    return raw


def _read_ttl(values: Mapping[str, str]) -> int:
    raw = (values.get("GAME_AGENT_SESSION_TTL_SECONDS") or "").strip()
    if not raw:
        return DEFAULT_SESSION_TTL_SECONDS
    try:
        ttl = int(raw)
    except ValueError as exc:
        raise ConfigError("GAME_AGENT_SESSION_TTL_SECONDS 必须是正整数（秒）。") from exc
    if ttl <= 0:
        raise ConfigError("GAME_AGENT_SESSION_TTL_SECONDS 必须是正整数（秒）。")
    return ttl
