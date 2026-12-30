"""环境变量配置。

配置只能在进程启动时从环境读取；缺少必需项时抛出 ConfigError，
由启动入口转成可读的中文错误并以非零状态退出。
"""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

# 7 天会话有效期（秒）。
DEFAULT_SESSION_TTL_SECONDS = 7 * 24 * 60 * 60

# 显式设置、缺失即启动失败的环境变量。
REQUIRED_ENV_VARS = ("GAME_AGENT_DATA_DIR", "APP_PASSWORD")
# LLM_MODE=openai 时必须显式设置；fake 模式不要求任何 OpenAI 配置。
OPENAI_REQUIRED_ENV_VARS = ("OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL")

# 默认真实模型；fake 模式用于演示与测试，不需要 API key。
DEFAULT_LLM_MODE = "openai"
VALID_LLM_MODES = frozenset({"fake", "openai"})
DEFAULT_OPENAI_TEMPERATURE = 0.3
DEFAULT_OPENAI_MAX_TOKENS = 8192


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
    openai_base_url: str = ""
    openai_api_key: str = ""
    openai_model: str = ""
    openai_temperature: float = DEFAULT_OPENAI_TEMPERATURE
    openai_max_tokens: int = DEFAULT_OPENAI_MAX_TOKENS

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        values = os.environ if env is None else env

        mode = _read_llm_mode(values)
        required = list(REQUIRED_ENV_VARS)
        if mode == "openai":
            required.extend(OPENAI_REQUIRED_ENV_VARS)

        missing = [name for name in required if not (values.get(name) or "").strip()]
        if missing:
            names = "、".join(missing)
            hint = (
                "（当前 LLM_MODE=openai；如只想使用脚本化假模型可设置 LLM_MODE=fake）"
                if mode == "openai"
                else ""
            )
            raise ConfigError(
                f"缺少必需的环境变量：{names}{hint}。请参考 .env.example 配置后重试。"
            )

        return cls(
            data_dir=Path(values["GAME_AGENT_DATA_DIR"]).expanduser(),
            app_password=values["APP_PASSWORD"],
            cookie_secure=_read_bool(values, "GAME_AGENT_COOKIE_SECURE"),
            session_ttl_seconds=_read_ttl(values),
            llm_mode=mode,
            openai_base_url=(values.get("OPENAI_BASE_URL") or "").strip(),
            openai_api_key=(values.get("OPENAI_API_KEY") or "").strip(),
            openai_model=(values.get("OPENAI_MODEL") or "").strip(),
            openai_temperature=_read_temperature(values),
            openai_max_tokens=_read_max_tokens(values),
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


def _read_temperature(values: Mapping[str, str]) -> float:
    raw = (values.get("OPENAI_TEMPERATURE") or "").strip()
    if not raw:
        return DEFAULT_OPENAI_TEMPERATURE
    try:
        temperature = float(raw)
    except ValueError as exc:
        raise ConfigError("OPENAI_TEMPERATURE 必须是 0 到 2 之间的数字。") from exc
    if not math.isfinite(temperature) or not 0 <= temperature <= 2:
        raise ConfigError("OPENAI_TEMPERATURE 必须是 0 到 2 之间的数字。")
    return temperature


def _read_max_tokens(values: Mapping[str, str]) -> int:
    raw = (values.get("OPENAI_MAX_TOKENS") or "").strip()
    if not raw:
        return DEFAULT_OPENAI_MAX_TOKENS
    try:
        max_tokens = int(raw)
    except ValueError as exc:
        raise ConfigError("OPENAI_MAX_TOKENS 必须是正整数。") from exc
    if max_tokens <= 0:
        raise ConfigError("OPENAI_MAX_TOKENS 必须是正整数。")
    return max_tokens
