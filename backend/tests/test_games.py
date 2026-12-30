"""游戏库的 HTTP API 行为：新建、列表、改名、删除、重启恢复与校验。"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

DEFAULT_TITLE = "未命名游戏"


def login(client: TestClient, password: str) -> None:
    response = client.post("/api/auth/login", json={"password": password})
    assert response.status_code == 204


def test_create_game_uses_default_title_and_creates_game_directory(
    client: TestClient, password: str, tmp_path: Path
) -> None:
    login(client, password)

    response = client.post("/api/games")

    assert response.status_code == 201
    game = response.json()
    assert game["title"] == DEFAULT_TITLE
    assert game["running"] is False
    assert isinstance(game["id"], str) and game["id"]

    game_dir = tmp_path / "data" / "games" / game["id"]
    assert game_dir.is_dir()
    meta = json.loads((game_dir / "meta.json").read_text(encoding="utf-8"))
    assert meta["id"] == game["id"]
    assert meta["title"] == DEFAULT_TITLE
    assert meta["createdAt"] == game["createdAt"]
    assert meta["updatedAt"] == game["updatedAt"]
    # 元数据原子写入：目录里只留下最终的 meta.json，没有临时文件残留。
    assert [path.name for path in game_dir.iterdir()] == ["meta.json"]


def test_list_returns_all_games_newest_first(client: TestClient, password: str) -> None:
    login(client, password)
    first = client.post("/api/games").json()
    second = client.post("/api/games").json()

    response = client.get("/api/games")

    assert response.status_code == 200
    games = response.json()["games"]
    assert [game["id"] for game in games] == [second["id"], first["id"]]
    assert all(game["title"] == DEFAULT_TITLE for game in games)
    assert all(game["running"] is False for game in games)


def test_list_is_empty_for_fresh_data_directory(client: TestClient, password: str) -> None:
    login(client, password)

    response = client.get("/api/games")

    assert response.status_code == 200
    assert response.json() == {"games": []}


def test_get_returns_metadata_and_running_flag(client: TestClient, password: str) -> None:
    login(client, password)
    created = client.post("/api/games").json()

    response = client.get(f"/api/games/{created['id']}")

    assert response.status_code == 200
    assert response.json() == created


def test_get_unknown_game_returns_404(client: TestClient, password: str) -> None:
    login(client, password)

    assert client.get("/api/games/unknown-game-id").status_code == 404
    assert client.get("/api/games/AAAAAAAAAAAAAAAA").status_code == 404


def test_rename_game_updates_title_and_persists(
    client: TestClient, password: str, tmp_path: Path
) -> None:
    login(client, password)
    created = client.post("/api/games").json()
    time.sleep(0.002)

    response = client.patch(
        f"/api/games/{created['id']}", json={"title": "  贪吃蛇  "}
    )

    assert response.status_code == 200
    renamed = response.json()
    assert renamed["title"] == "贪吃蛇"
    assert renamed["createdAt"] == created["createdAt"]
    assert renamed["updatedAt"] > created["updatedAt"]
    meta = json.loads(
        (tmp_path / "data" / "games" / created["id"] / "meta.json").read_text(
            encoding="utf-8"
        )
    )
    assert meta["title"] == "贪吃蛇"
    assert meta["updatedAt"] == renamed["updatedAt"]
    assert client.get(f"/api/games/{created['id']}").json()["title"] == "贪吃蛇"


@pytest.mark.parametrize(
    "payload",
    [
        {"title": ""},
        {"title": "   "},
        {"title": "长" * 81},
        {},
        {"title": 123},
    ],
)
def test_rename_rejects_invalid_titles(
    client: TestClient, password: str, payload: dict[str, object], tmp_path: Path
) -> None:
    login(client, password)
    created = client.post("/api/games").json()

    response = client.patch(f"/api/games/{created['id']}", json=payload)

    assert response.status_code == 422
    meta = json.loads(
        (tmp_path / "data" / "games" / created["id"] / "meta.json").read_text(
            encoding="utf-8"
        )
    )
    assert meta["title"] == DEFAULT_TITLE


def test_rename_unknown_game_returns_404(client: TestClient, password: str) -> None:
    login(client, password)

    response = client.patch("/api/games/unknown-game-id", json={"title": "新标题"})

    assert response.status_code == 404


def test_delete_game_removes_directory_and_makes_game_unreachable(
    client: TestClient, password: str, tmp_path: Path
) -> None:
    login(client, password)
    kept = client.post("/api/games").json()
    deleted = client.post("/api/games").json()
    # 模拟游戏已有内容文件。
    (tmp_path / "data" / "games" / deleted["id"] / "index.html").write_text(
        "<!doctype html><title>旧游戏</title>", encoding="utf-8"
    )

    response = client.delete(f"/api/games/{deleted['id']}")

    assert response.status_code == 204
    assert not (tmp_path / "data" / "games" / deleted["id"]).exists()
    assert [game["id"] for game in client.get("/api/games").json()["games"]] == [
        kept["id"]
    ]
    assert client.get(f"/api/games/{deleted['id']}").status_code == 404
    assert client.delete(f"/api/games/{deleted['id']}").status_code == 404
    assert client.patch(
        f"/api/games/{deleted['id']}", json={"title": "复活"}
    ).status_code == 404
    # 预览路由属于后续 ticket；这里只要求删除后不再存在可预览路径。
    assert client.get(f"/preview/{deleted['id']}/index.html").status_code == 404
    assert client.get(f"/preview/{deleted['id']}/").status_code == 404


def test_delete_unknown_game_returns_404(client: TestClient, password: str) -> None:
    login(client, password)

    assert client.delete("/api/games/unknown-game-id").status_code == 404


def test_restart_rebuilds_list_from_data_directory(
    make_client, password: str, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    with make_client(data_dir=data_dir) as client:
        login(client, password)
        kept = client.post("/api/games").json()
        client.patch(f"/api/games/{kept['id']}", json={"title": "贪吃蛇"})
        removed = client.post("/api/games").json()
        client.delete(f"/api/games/{removed['id']}")

    with make_client(data_dir=data_dir) as client:
        login(client, password)
        games = client.get("/api/games").json()["games"]

        assert [game["id"] for game in games] == [kept["id"]]
        assert games[0]["title"] == "贪吃蛇"
        assert games[0]["createdAt"] == kept["createdAt"]
        assert games[0]["running"] is False
        assert client.get(f"/api/games/{kept['id']}").json()["title"] == "贪吃蛇"
        assert client.get(f"/api/games/{removed['id']}").status_code == 404


def test_startup_ignores_unrecognized_or_corrupt_game_directories(
    make_client, password: str, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    games_dir = data_dir / "games"

    # 非法目录名（含路径分隔符语义的字符）不应被当作游戏加载。
    bad_name = games_dir / "bad!name"
    bad_name.mkdir(parents=True)
    (bad_name / "meta.json").write_text(
        json.dumps({"id": "bad!name", "title": "非法"}),
        encoding="utf-8",
    )
    # 缺失元数据的目录、损坏的 JSON、标识与目录名不一致的元数据都跳过。
    (games_dir / "missing-meta-dir").mkdir(parents=True)
    corrupt = games_dir / "CORRUPTGAMEDIR"
    corrupt.mkdir()
    (corrupt / "meta.json").write_text("{ not json", encoding="utf-8")
    mismatch = games_dir / "MISMATCHDIR0000"
    mismatch.mkdir()
    (mismatch / "meta.json").write_text(
        json.dumps(
            {
                "id": "OTHERGAMEID0000",
                "title": "错位",
                "createdAt": "2026-01-01T00:00:00.000000Z",
                "updatedAt": "2026-01-01T00:00:00.000000Z",
            }
        ),
        encoding="utf-8",
    )

    # 符号链接指向数据目录外的合法内容，也不应被当作游戏。
    outside = tmp_path / "outside-game"
    outside.mkdir()
    (outside / "meta.json").write_text(
        json.dumps(
            {
                "id": "LINKEDGAMEDIR00",
                "title": "目录外的游戏",
                "createdAt": "2026-01-01T00:00:00.000000Z",
                "updatedAt": "2026-01-01T00:00:00.000000Z",
            }
        ),
        encoding="utf-8",
    )
    (games_dir / "LINKEDGAMEDIR00").symlink_to(outside, target_is_directory=True)

    with make_client(data_dir=data_dir) as client:
        login(client, password)

        assert client.get("/api/games").json() == {"games": []}
        for path in [
            "/api/games/bad%21name",
            "/api/games/missing-meta-dir",
            "/api/games/CORRUPTGAMEDIR",
            "/api/games/MISMATCHDIR0000",
            "/api/games/LINKEDGAMEDIR00",
        ]:
            assert client.get(path).status_code == 404, path


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("GET", "/api/games", None),
        ("POST", "/api/games", None),
        ("GET", "/api/games/unknown-game-id", None),
        ("PATCH", "/api/games/unknown-game-id", {"title": "新标题"}),
        ("DELETE", "/api/games/unknown-game-id", None),
    ],
)
def test_game_endpoints_require_login(
    client: TestClient,
    method: str,
    path: str,
    payload: dict[str, object] | None,
) -> None:
    response = client.request(method, path, json=payload)

    assert response.status_code == 401


@pytest.mark.parametrize(
    "raw_path",
    [
        "/api/games/..%2F..%2Fetc",
        "/api/games/%2e%2e%2f%2e%2e%2fetc",
        "/api/games/..%5C..%5Cetc",
        "/api/games/..%252F..%252Fetc",
        "/api/games/%00evil",
    ],
)
def test_game_paths_reject_traversal_and_invalid_ids(
    client: TestClient, password: str, tmp_path: Path, raw_path: str
) -> None:
    login(client, password)
    sentinel = tmp_path / "data" / "secret"
    sentinel.mkdir(parents=True)
    (sentinel / "meta.json").write_text("{}", encoding="utf-8")

    for method in ("GET", "PATCH", "DELETE"):
        response = client.request(method, raw_path, json={"title": "x"} if method == "PATCH" else None)

        assert response.status_code == 404, f"{method} {raw_path}"

    assert (sentinel / "meta.json").is_file()
    assert client.get("/api/games").json() == {"games": []}


def test_game_ids_are_random_and_url_safe(client: TestClient, password: str) -> None:
    login(client, password)

    ids = [client.post("/api/games").json()["id"] for _ in range(20)]

    assert len(set(ids)) == 20
    for game_id in ids:
        assert len(game_id) >= 16
        assert game_id.replace("-", "").replace("_", "").isalnum()
