"""后端进程入口。

用法：
    python -m app          启动服务（127.0.0.1:8000）
    python -m app --check  校验配置、准备数据目录并打印运行上限，随后退出
"""

from __future__ import annotations

import sys

from .config import ConfigError, Settings


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    check_only = "--check" in args

    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(f"启动失败：{exc}", file=sys.stderr)
        return 1

    from .main import create_app

    try:
        app = create_app(settings)
    except ConfigError as exc:
        print(f"启动失败：{exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"启动失败：无法准备数据目录 {settings.data_dir}：{exc}", file=sys.stderr)
        return 1

    if check_only:
        print("配置检查通过。")
        print(
            "运行上限："
            f"单次读取字符数={settings.max_read_chars}，"
            f"每轮工具调用上限={settings.max_tool_calls_per_run}，"
            f"每轮超时秒数={settings.run_timeout_seconds}"
        )
        return 0

    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
