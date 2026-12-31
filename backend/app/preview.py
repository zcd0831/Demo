"""游戏预览：公开但锁在游戏目录内，带严格 CSP 响应头。

预览不要求登录：sandbox iframe 是 opaque origin，子资源请求不会带上
会话 cookie；因此这里只依赖不可猜的 gameId 与目录约束来保护数据。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response

from .agent import ALLOWED_EXTENSIONS, has_internal_segment
from .games import GameNotFound, GameStore

PREVIEW_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "media-src 'self' data: blob:; "
    "connect-src 'none'; "
    "base-uri 'none'; "
    "form-action 'none'; "
    "object-src 'none'"
)

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
}


def _media_type(path_name: str) -> str:
    suffix = "." + path_name.rsplit(".", 1)[-1].lower() if "." in path_name else ""
    return _CONTENT_TYPES.get(suffix, "application/octet-stream")


def create_preview_router(store: GameStore) -> APIRouter:
    router = APIRouter(tags=["preview"])

    def resolve_file(game_id: str, file_path: str):
        try:
            game_dir = store.directory(game_id).resolve()
        except (GameNotFound, ValueError) as exc:
            raise HTTPException(status_code=404, detail="游戏不存在") from exc
        raw = file_path.strip("/")
        if not raw:
            raw = "index.html"
        if "\x00" in raw:
            raise HTTPException(status_code=404, detail="文件不存在")
        candidate = (game_dir / raw).resolve()
        if candidate != game_dir and not candidate.is_relative_to(game_dir):
            raise HTTPException(status_code=404, detail="文件不存在")
        if candidate.is_dir():
            candidate = (candidate / "index.html").resolve()
        relative = candidate.relative_to(game_dir).as_posix()
        if has_internal_segment(relative):
            raise HTTPException(status_code=404, detail="文件不存在")
        if candidate.suffix.lower() not in ALLOWED_EXTENSIONS:
            raise HTTPException(status_code=404, detail="文件不存在")
        if not candidate.is_file():
            raise HTTPException(status_code=404, detail="文件不存在")
        return candidate

    @router.get("/preview/{game_id}")
    @router.get("/preview/{game_id}/")
    @router.get("/preview/{game_id}/{file_path:path}")
    def preview(game_id: str, file_path: str = "") -> Response:
        # 同一路由的多个装饰器共用签名；根路径时 file_path 为空。
        target = resolve_file(game_id, file_path)
        try:
            body = target.read_bytes()
        except OSError as exc:
            raise HTTPException(status_code=404, detail="文件不存在") from exc
        return Response(
            content=body,
            media_type=_media_type(target.name),
            headers={
                "Content-Security-Policy": PREVIEW_CSP,
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-cache",
            },
        )

    return router
