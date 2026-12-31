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

# 默认真实模型；fake 模式用于演示与测试，不需要 API key。
DEFAULT_LLM_MODE = "openai"
VALID_LLM_MODES = frozenset({"fake", "openai"})
DEFAULT_OPENAI_TEMPERATURE = 0.3
DEFAULT_OPENAI_MAX_TOKENS = 8192
# 模型 profile 无法识别窗口且未显式配置时的摘要预算回退值。
DEFAULT_CONTEXT_WINDOW_TOKENS = 128_000

# 单次 read_file 的默认/上限字符数、每轮工具调用次数上限与每轮总超时（秒）。
DEFAULT_MAX_READ_CHARS = 100_000
DEFAULT_MAX_TOOL_CALLS_PER_RUN = 100
DEFAULT_RUN_TIMEOUT_SECONDS = 600


class ConfigError(RuntimeError):
    """配置缺失或取值非法。"""


@dataclass(frozen=True, slots=True)
class Settings:
    """一次应用启动所需的全部配置。"""

    data_dir: Path
    app_password: str
    cookie_secure: bool = False
    session_ttl_seconds: int = DEFAULT_SESSION_TTL_SECONDS
    # 显式覆盖摘要预算的模型上下文窗口；未设置时使用模型 profile 或回退值。
    context_window_tokens: int | None = None
    llm_mode: str = DEFAULT_LLM_MODE
    openai_base_url: str = ""
    openai_api_key: str = ""
    openai_model: str = ""
    openai_temperature: float = DEFAULT_OPENAI_TEMPERATURE
    openai_max_tokens: int = DEFAULT_OPENAI_MAX_TOKENS
    max_read_chars: int = DEFAULT_MAX_READ_CHARS
    max_tool_calls_per_run: int = DEFAULT_MAX_TOOL_CALLS_PER_RUN
    run_timeout_seconds: int = DEFAULT_RUN_TIMEOUT_SECONDS

    def __post_init__(self) -> None:
        # Settings 是应用启动的唯一配置入口：无论来自环境变量还是直接构造，
        # 都在这里做同一份必填校验与数据目录位置校验。
        _validate_openai_config(self)
        _validate_context_window_tokens(self)
        _validate_run_limits(self)
        _reject_data_dir_in_repo(self.data_dir)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        values = os.environ if env is None else env

        mode = _read_llm_mode(values)
        missing = [
            name for name in REQUIRED_ENV_VARS if not (values.get(name) or "").strip()
        ]
        if missing:
            names = "、".join(missing)
            raise ConfigError(
                f"缺少必需的环境变量：{names}。请参考 .env.example 配置后重试。"
            )

        return cls(
            data_dir=Path(values["GAME_AGENT_DATA_DIR"]).expanduser(),
            app_password=values["APP_PASSWORD"],
            cookie_secure=_read_bool(values, "GAME_AGENT_COOKIE_SECURE"),
            session_ttl_seconds=_read_ttl(values),
            context_window_tokens=_read_optional_positive_int(
                values, "GAME_AGENT_CONTEXT_WINDOW_TOKENS"
            ),
            llm_mode=mode,
            openai_base_url=(values.get("OPENAI_BASE_URL") or "").strip(),
            openai_api_key=(values.get("OPENAI_API_KEY") or "").strip(),
            openai_model=(values.get("OPENAI_MODEL") or "").strip(),
            openai_temperature=_read_temperature(values),
            openai_max_tokens=_read_max_tokens(values),
            max_read_chars=_read_positive_int(
                values, "GAME_AGENT_MAX_READ_CHARS", DEFAULT_MAX_READ_CHARS
            ),
            max_tool_calls_per_run=_read_positive_int(
                values,
                "GAME_AGENT_MAX_TOOL_CALLS_PER_RUN",
                DEFAULT_MAX_TOOL_CALLS_PER_RUN,
            ),
            run_timeout_seconds=_read_positive_int(
                values,
                "GAME_AGENT_RUN_TIMEOUT_SECONDS",
                DEFAULT_RUN_TIMEOUT_SECONDS,
            ),
        )


def _validate_openai_config(settings: Settings) -> None:
    """LLM_MODE=openai 时要求 base URL、key、model 三项都显式提供。"""
    if settings.llm_mode != "openai":
        return
    missing = [
        name
        for name, value in (
            ("OPENAI_BASE_URL", settings.openai_base_url),
            ("OPENAI_API_KEY", settings.openai_api_key),
            ("OPENAI_MODEL", settings.openai_model),
        )
        if not value.strip()
    ]
    if missing:
        names = "、".join(missing)
        raise ConfigError(
            f"缺少必需的环境变量：{names}"
            "（当前 LLM_MODE=openai；如只想使用脚本化假模型可设置 LLM_MODE=fake）。"
            "请参考 .env.example 配置后重试。"
        )


def _validate_context_window_tokens(settings: Settings) -> None:
    """显式配置的上下文窗口必须是正整数；None 表示使用 profile 或回退值。"""
    if settings.context_window_tokens is not None:
        _require_positive_int(
            settings.context_window_tokens, "GAME_AGENT_CONTEXT_WINDOW_TOKENS"
        )


def _validate_run_limits(settings: Settings) -> None:
    """直接构造 Settings 时也保证运行上限是正整数。"""
    _require_positive_int(settings.max_read_chars, "GAME_AGENT_MAX_READ_CHARS")
    _require_positive_int(
        settings.max_tool_calls_per_run, "GAME_AGENT_MAX_TOOL_CALLS_PER_RUN"
    )
    _require_positive_int(
        settings.run_timeout_seconds,
        "GAME_AGENT_RUN_TIMEOUT_SECONDS",
        message="GAME_AGENT_RUN_TIMEOUT_SECONDS 必须是正整数（秒）。",
    )


def _is_positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _require_positive_int(
    value: object, name: str, *, message: str | None = None
) -> None:
    if not _is_positive_int(value):
        raise ConfigError(message or f"{name} 必须是正整数。")


def repository_root() -> Path | None:
    """返回源码所在的仓库根目录；作为已安装包运行、无法识别时返回 None。"""
    root = Path(__file__).resolve().parents[2]
    if (root / ".git").exists() and (root / "backend").is_dir():
        return root
    return None


def _reject_data_dir_in_repo(data_dir: Path) -> None:
    """数据目录必须位于仓库之外，避免游戏内容、消息与事件被提交进版本库。"""
    repo = repository_root()
    if repo is None:
        return
    resolved = data_dir.expanduser().resolve()
    if resolved == repo or resolved.is_relative_to(repo):
        raise ConfigError(
            "GAME_AGENT_DATA_DIR 不能位于仓库目录内"
            f"（当前为 {resolved}，仓库根目录为 {repo}）；"
            "请改用仓库之外、后端进程可写的目录，例如 /var/lib/game-agent。"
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


def _read_optional_positive_int(
    values: Mapping[str, str], name: str
) -> int | None:
    raw = (values.get(name) or "").strip()
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} 必须是正整数。") from exc
    if value <= 0:
        raise ConfigError(f"{name} 必须是正整数。")
    return value


def _read_positive_int(
    values: Mapping[str, str], name: str, default: int
) -> int:
    value = _read_optional_positive_int(values, name)
    return default if value is None else value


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
