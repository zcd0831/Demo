#!/usr/bin/env bash
# 同时启动本地后端与前端；任一方退出时清理另一方。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

export PATH="$HOME/.local/bin:$PATH"

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

# 先校验配置：缺变量时在启动前端之前就给出明确错误。
(cd backend && uv run python -m app --check)

backend_pid=""
frontend_pid=""
cleanup() {
  if [ -n "$backend_pid" ]; then kill "$backend_pid" 2>/dev/null || true; fi
  if [ -n "$frontend_pid" ]; then kill "$frontend_pid" 2>/dev/null || true; fi
  wait 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT TERM

# 直接运行 venv 里的 Python 与本地 vite 可执行文件，
# 清理时能准确结束这两个进程（避免 pnpm/uv 子进程残留）。
(cd backend && exec .venv/bin/python -m app) &
backend_pid=$!
(cd frontend && exec ./node_modules/.bin/vite) &
frontend_pid=$!

set +e
wait -n "$backend_pid" "$frontend_pid"
status=$?
set -e
exit "$status"
