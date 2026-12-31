SHELL := /bin/bash
.DEFAULT_GOAL := help

# uv 安装在 $HOME/.local/bin，make 不会自动加载交互 shell 的 PATH。
export PATH := $(HOME)/.local/bin:$(PATH)

.PHONY: help install dev test build

help:
	@echo "make dev      同时启动后端（127.0.0.1:8000）与前端（127.0.0.1:5173）"
	@echo "make test     运行后端测试、前端类型检查与前端测试"
	@echo "make build    构建前端"
	@echo "make install  安装后端与前端依赖"

install:
	cd backend && uv sync
	cd frontend && pnpm install --frozen-lockfile

dev: install
	bash scripts/dev.sh

test: install
	cd backend && uv run pytest
	cd frontend && pnpm typecheck
	cd frontend && pnpm test

build: install
	cd frontend && pnpm build
